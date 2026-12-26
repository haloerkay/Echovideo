"""Exercise historical bindings through the actual proposal/ledger/skill loop."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from test_autonomous_v1 import Provider, check_read, config, days, run
from test_plan_proposal import clarify, payload

from echoagent import history, metric_history, preparation, read_bindings
from echoagent.business import SHANGHAI
from echoagent.contracts import AgentError, Outcome
from echoagent.service import Service

NO_TARGET = "统计前天这一天的弹幕总条数。"
SELECT = "视频1002，按刚才的日期。"
EARLY = "查视频1001前天的弹幕数就行。"
SWITCH = "现在看视频1002昨天的弹幕条数。"
BACK = "第一个视频，还是大前天。"


@pytest.fixture
async def agent(request):
    fake = Provider()
    svc = Service(config(storage_normalized=getattr(request, "param", False)), httpx.MockTransport(fake))
    await svc.start()
    try:
        yield svc, await svc.bridge.principal("demo"), fake
    finally:
        await svc.close()


async def reply(agent, prior, text=SELECT, **kwargs):
    return await run(agent, text, prior, replyToRunId=prior["snapshot"]["runId"], **kwargs)


def verify(row, video, offset):
    check_read(row, "metric")
    assert row["tools"] == ["read_skill", "query_video_metrics"]
    assert days(row) == [offset]
    assert row["evidence"][0]["data"]["videoId"] == video
    assert row["evidence"][0]["runId"] == row["snapshot"]["runId"]
    assert "metricReference" not in json.dumps(row)


def stopped(row, *, status="NEEDS_INPUT"):
    assert row["snapshot"]["status"] == status
    assert row["snapshot"]["answer"] is None
    assert not row["tools"] and not row["evidence"]
    if status == "FAILED":
        assert row["snapshot"]["errorCode"] == "FORBIDDEN"


def proposal_facts(fake):
    request = json.loads(fake.prompts[-1][-1]["content"])
    assert "video" not in request["missing"]
    facts = {fact["ref"]: fact["value"] for fact in request["facts"]}
    sources = {fact["ref"]: fact["source"] for fact in request["facts"]}
    assert facts["history_kind"] == "metric"
    if "date_mentions" in facts:
        assert sources["history_date"] == "message"
    else:
        assert sources["history_date"] == "history"
    return facts


@pytest.mark.parametrize("agent", [False, True], indirect=True)
@pytest.mark.parametrize("selection", [SELECT, "1002", "视频 1002", "用视频1002，同一天"])
async def test_fill_only_the_missing_video(agent, selection):
    _, _, model = agent
    prior = await run(agent, NO_TARGET)
    stopped(prior)
    row = await reply(agent, prior, selection)
    verify(row, 1002, 2)
    facts = proposal_facts(model)
    assert facts["message"] == selection
    assert facts["history_date"] == row["meta"]["metricDate"]
    assert facts["history_video"] == "1002"
    assert NO_TARGET not in json.dumps(model.prompts[-1], ensure_ascii=False)


async def test_model_requested_missing_target_instead_of_compiler(agent):
    agent[2].plan = clarify()
    first = await run(agent, "昨天的弹幕数")
    stopped(first)
    agent[2].plan = payload()
    verify(await reply(agent, first, "视频1002"), 1002, 1)


async def test_days_frozen_at_first_admission_across_midnight(agent):
    svc, p, _ = agent
    first = await run(agent, "查昨天的弹幕条数")
    # Move the original request to just before Shanghai midnight, keeping the
    # clarification inside the 24h reply interval even late in the day.
    midnight = datetime.now(SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0)
    first["snapshot"]["createdAt"] = (midnight - timedelta(seconds=2)).isoformat()
    first["events"][-1]["at"] = (midnight - timedelta(seconds=1)).isoformat()
    await svc.store.put(p.owner, "runs", first["snapshot"]["runId"], first)
    verify(await reply(agent, first), 1002, 2)


@pytest.mark.parametrize(
    "invalid", ["1002，1001", "视频1001或1002", "1002 123", "视频1002，今天", "视频1002再发评论"]
)
async def test_reply_cannot_smuggle_more_conditions(agent, invalid):
    first = await run(agent, NO_TARGET)
    stopped(await reply(agent, first, invalid))
    assert len(agent[2].prompts) == 1


@pytest.mark.parametrize(
    "original", ["昨天和前天的弹幕数量对比", "今天的弹幕数", "昨晚弹幕总数", "昨天仅红色弹幕的条数"]
)
async def test_does_not_invent_a_missing_or_ambiguous_day(agent, original):
    first = await run(agent, original)
    stopped(first)
    stopped(await reply(agent, first))
    assert not agent[2].calls


async def test_reply_original_owner_session_and_expiry_are_required(agent):
    svc, p, _ = agent
    first = await run(agent, NO_TARGET)
    other = await run(agent, NO_TARGET)
    rid = first["snapshot"]["runId"]
    with pytest.raises(AgentError, match="CLARIFICATION_CONFLICT"):
        await run(agent, SELECT, other, replyToRunId=rid)
    with pytest.raises(AgentError, match="SESSION_NOT_FOUND"):
        await reply((svc, replace(p, user="other"), None), first)
    first["events"][-1]["at"] = (datetime.now(UTC) - timedelta(hours=24)).isoformat()
    await svc.store.put(p.owner, "runs", rid, first)
    with pytest.raises(AgentError, match="CLARIFICATION_CONFLICT"):
        await reply(agent, first)
    assert not agent[2].calls


async def test_preflight_rejects_non_creator_reply(agent):
    first = await run(agent, NO_TARGET)
    stopped(await reply(agent, first, "视频2001"), status="FAILED")
    assert len(agent[2].prompts) == 1


@pytest.mark.parametrize("agent", [False, True], indirect=True)
@pytest.mark.parametrize("selector", ["还是头一次问的日期。", "最早那次查的日期", "第一轮统计的日期呢"])
async def test_first_query_is_not_the_earliest_calendar_day(agent, selector):
    first = await run(agent, EARLY)
    second = await run(agent, "刚说的视频昨天呢？", first)
    third = await run(agent, "改为大前天", second)
    verify(third, 1001, 3)
    row = await run(agent, selector, third)
    verify(row, 1001, 2)
    assert proposal_facts(agent[2])["history_date"] == first["meta"]["metricDate"]
    assert row["evidence"][0]["id"] != first["evidence"][0]["id"]


@pytest.mark.parametrize("agent", [False, True], indirect=True)
@pytest.mark.parametrize("selector", [BACK, "第一部视频大前天呢", "最初那条视频，还是大前日"])
async def test_first_video_is_a_fresh_read_with_original_message(agent, selector):
    first = await run(agent, EARLY)
    second = await run(agent, SWITCH, first)
    verify(second, 1002, 1)
    row = await run(agent, selector, second)
    verify(row, 1001, 3)
    facts = proposal_facts(agent[2])
    assert facts["message"] == selector and facts["history_video"] == "1001"
    assert row["snapshot"]["task"]["originalQuery"] == selector
    assert first["snapshot"]["runId"] not in str(facts)
    assert first["evidence"][0]["id"] not in str(facts)


@pytest.mark.parametrize(
    "selector",
    [
        "最早那次查的日期",
        "第一部视频",
        "第一部视频今天",
        "第一部视频昨天和前天",
        "第一部视频还是视频1002昨天",
        "不要查第一部视频昨天",
    ],
)
async def test_ambiguous_or_negated_reference_stops_before_proposal(agent, selector):
    first = await run(agent, EARLY)
    second = await run(agent, SWITCH, first)
    stopped(await run(agent, selector, second))
    assert len(agent[2].prompts) == 2


async def test_first_dual_day_has_no_unique_day(agent):
    first = await run(agent, "对比视频1001昨天和前天的弹幕数")
    second = await run(agent, EARLY, first)
    stopped(await run(agent, "还是头一次问的日期", second))


async def test_page_conflict_and_absent_history_never_use_page_defaults(agent):
    page = dict(context={"videoId": "1002"})
    stopped(await run(agent, BACK, **page))
    first = await run(agent, EARLY)
    second = await run(agent, SWITCH, first)
    stopped(await run(agent, BACK, second, **page))
    assert len(agent[2].prompts) == 2


@pytest.mark.parametrize(
    "failure",
    [
        "deleted",
        "mislinked",
        "session",
        "turn",
        "owner",
        "run",
        "scope",
        "day",
        "version",
        "complete",
        "empty",
        "answer",
        "message",
        "terminal",
    ],
)
async def test_corrupt_earlier_record_does_not_redirect_to_recent_target(agent, failure, monkeypatch):
    svc, p, model = agent
    first = await run(agent, EARLY)
    second = await run(agent, SWITCH, first)
    rid = first["snapshot"]["runId"]
    e, snap = first["evidence"][0], first["snapshot"]
    if failure == "deleted":
        await svc.store.delete(p.owner, "runs", rid)
    else:
        mutate = {
            "mislinked": lambda: first.update(previous=second["snapshot"]["runId"]),
            "session": lambda: snap.update(sessionId="other"),
            "turn": lambda: snap.update(turnSeq=2),
            "owner": lambda: e["owner"].update(userId="other"),
            "run": lambda: e.update(runId=second["snapshot"]["runId"]),
            "scope": lambda: e["owner"].update(videoIds=[1002]),
            "day": lambda: e["data"].update(date="2020-01-01"),
            "version": lambda: e["data"].update(metricVersion="unknown"),
            "complete": lambda: e["data"].update(complete=False),
            "empty": lambda: first.update(evidence=[]),
            "answer": lambda: snap["answer"].update(evidenceIds=[]),
            "message": lambda: first.update(messages=[]),
            "terminal": lambda: first["events"].pop(),
        }
        mutate[failure]()
        await svc.store.put(p.owner, "runs", rid, first)
    metric = AsyncMock(side_effect=AssertionError("unexpected business read"))
    monkeypatch.setattr(svc.bridge, "demo_metric", metric)
    stopped(await run(agent, BACK, second))
    assert len(model.prompts) == 2
    metric.assert_not_awaited()


@pytest.mark.parametrize("during_proposal", [False, True])
async def test_earlier_creator_revoked_even_if_publicly_readable(agent, monkeypatch, during_proposal):
    svc, _, model = agent
    first = await run(agent, EARLY)
    second = await run(agent, SWITCH, first)
    allowed = svc.bridge.allowed

    async def revoked(p, video_id, readable=False):
        if video_id == "1001" and not readable:
            return False
        return await allowed(p, video_id, readable)

    async def revoke():
        monkeypatch.setattr(svc.bridge, "allowed", revoked)

    if during_proposal:
        model.pause = revoke
    else:
        await revoke()
    stopped(await run(agent, BACK, second), status="FAILED")
    assert len(model.prompts) == 2 + int(during_proposal)
    assert len(model.calls) == 2


async def test_revocation_of_intermediate_owner_while_awaiting_tool(agent, monkeypatch):
    svc, _, model = agent
    first = await run(agent, EARLY)
    second = await run(agent, SWITCH, first)
    allowed = svc.bridge.allowed

    async def revoked(p, video_id, readable=False):
        if video_id == "1002" and not readable and len(model.calls) > 2:
            return False
        return await allowed(p, video_id, readable)

    monkeypatch.setattr(svc.bridge, "allowed", revoked)
    stopped(await run(agent, BACK, second), status="FAILED")
    assert len(model.calls) == 3


async def test_lost_intermediate_turn_while_awaiting_proposal(agent):
    svc, p, model = agent
    first = await run(agent, EARLY)
    second = await run(agent, SWITCH, first)
    third = await run(agent, "那前天呢", second)

    async def remove():
        await svc.store.delete(p.owner, "runs", second["snapshot"]["runId"])

    model.pause = remove
    stopped(await run(agent, BACK, third))
    assert len(model.calls) == 3


@pytest.mark.parametrize("actions", [("overview",), ("catalog",), ("metric", "draft")])
async def test_mislabeled_plan_cannot_expand_a_prepared_reference(agent, actions):
    first = await run(agent, EARLY)
    second = await run(agent, SWITCH, first)
    agent[2].plan = payload(*actions)
    stopped(await run(agent, BACK, second))
    assert len(agent[2].calls) == 2


async def test_bounded_prefix_rejects_truncation(agent, monkeypatch):
    first = await run(agent, EARLY)
    second = await run(agent, SWITCH, first)
    monkeypatch.setattr(history, "_WINDOW", 1)
    stopped(await run(agent, BACK, second))
    assert len(agent[2].prompts) == 2


async def test_transient_reference_is_not_an_ambient_grant(agent):
    svc, p, _ = agent
    first = await run(agent, EARLY)
    second = await run(agent, SWITCH, first)
    current = await run(agent, BACK, second)
    task = await svc.prepare(p, current)
    enriched = await metric_history.enrich(svc, task)
    assert not isinstance(enriched, Outcome)
    assert metric_history.bound(enriched)
    for changed in (
        replace(enriched, run_id="other"),
        replace(enriched, session_id="other"),
        replace(enriched, principal=replace(p, tenant="other")),
        replace(enriched, message="昨天的弹幕数"),
        replace(enriched, context={"videoId": "1002"}),
        replace(enriched, previous=dict(metricReference={"day": "2026-01-01", "video": "1001"})),
    ):
        assert not metric_history.bound(changed)
        assert not read_bindings.statistics(changed, None, demo=True, overview=False)
    assert not read_bindings.statistics(enriched, "1002", demo=True, overview=False)
    assert not read_bindings.statistics(enriched, None, demo=True, overview=True)
    assert "metricReference" not in repr(preparation.prepare(enriched))
