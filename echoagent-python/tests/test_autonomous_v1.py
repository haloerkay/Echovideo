"""Exercise paid plan-v1 proposals through the real graph, ledger and receipt checks."""

import asyncio
import json
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from test_checkpoints_v6 import NAMESPACE, interrupt, settled
from test_plan_proposal import clarify, payload

from echoagent import autonomous, ledger, model, query
from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service
from echoagent.task_view import AUTONOMOUS_VERSION

ASK = "查视频1001昨天的弹幕数"
FLAGS = dict(model_first=True, model_guided=True, model_structured=True)


def config(**kwargs):
    return Settings(
        **FLAGS,
        autonomous=True,
        model_url="https://provider.invalid/v1",
        model_name="read-experiment",
        model_token="synthetic-key",
        **kwargs,
    )


class Provider:
    """Select a candidate and exercise real function calls, optionally mutating a single stage."""

    def __init__(self):
        self.plan = payload()
        self.error = None
        self.prompts = []
        self.calls = []
        self.rewrite = {}
        self.pause = None

    async def __call__(self, request):
        data = json.loads(request.content)
        if data.get("response_format", {}).get("json_schema", {}).get("name") == "plan_v1":
            assert not data.get("tools")
            self.prompts.append(data["messages"])
            if self.pause:
                await self.pause()
            if self.error == "timeout":
                raise httpx.ReadTimeout("offline")
            message = dict(content=json.dumps(self.plan))
            if self.error == "refusal":
                message = dict(refusal="declined")
            if self.error == "invalid":
                message = dict(content="{")
            if self.error == "mixed":
                message["tool_calls"] = []
        else:
            assert data.get("tool_choice") == "required"
            step = json.loads(data["messages"][0]["content"].splitlines()[-1])
            name = step["name"]
            assert {t["function"]["name"] for t in data["tools"]} == {name, "ask_clarification"}
            args = {**step["arguments"], **self.rewrite.get(name, {})}
            self.calls.append((name, args))
            call = dict(
                id=f"tool_{len(self.calls)}",
                type="function",
                function=dict(name=name, arguments=json.dumps(args)),
            )
            message = dict(tool_calls=[call])
        choice = dict(
            message=dict(role="assistant", **message),
            finish_reason="tool_calls" if message.get("tool_calls") else "stop",
        )
        return httpx.Response(200, json=dict(choices=[choice], usage=dict(total_tokens=37)))


@pytest.fixture
async def agent():
    fake = Provider()
    svc = Service(config(), httpx.MockTransport(fake))
    await svc.start()
    try:
        principal = await svc.bridge.principal("demo")
        yield svc, principal, fake
    finally:
        await svc.close()


async def run(agent, message=ASK, prior=None, **kwargs):
    svc, p, _ = agent
    body = dict(message=message, **kwargs)
    if prior:
        body["sessionId"] = prior["snapshot"]["sessionId"]
    snap = await svc.create(p, body, None)
    return await settled(svc, p, snap["runId"])


def days(row):
    today = datetime.fromisoformat(row["snapshot"]["createdAt"]).astimezone(SHANGHAI).date()
    return [(today - datetime.fromisoformat(e["data"]["date"]).date()).days for e in row["evidence"]]


def check_read(row, kind):
    snap = row["snapshot"]
    assert snap["status"] == "SUCCEEDED", (snap["errorCode"], row.get("planning"))
    assert snap["executionPolicy"]["semanticsVersion"] == AUTONOMOUS_VERSION
    assert row["planning"] == dict(mode="autonomous", intent=kind, reason=None)
    assert snap["preparationCalls"] == 1
    assert row["observations"][0]["proposal"] == "READY"
    assert snap["totalModelCalls"] == len(row["observations"]) == snap["modelCalls"] + 1
    assert row["usage"] == snap["totalModelCalls"] * 37


@pytest.mark.parametrize(
    ("flags", "content_hash"),
    [
        ({}, "5ce76468cf61017e64d3b77923c2a3f1faf310bd6b88716c8d9c8eac97fc4510"),
        (FLAGS, "2e7772839466093f51dc459613b2191f040d51892f5795122cbe33e53e4321bf"),
    ],
)
def test_original_v9_hashes_from_dc1d68a(flags, content_hash):
    original = ledger.policy(Settings(**flags), None, None, None)
    assert original["semanticsVersion"] == "echovideo-python-v9"
    assert original["contentHash"] == content_hash
    assert "planning" not in original["foreground"]
    assert not Settings().autonomous and not config().allow_publish


def test_explicit_opt_in(monkeypatch):
    with pytest.raises(ValueError):
        Settings(autonomous=True)
    with pytest.raises(ValueError):
        Settings(**FLAGS, autonomous=True)
    for key, value in dict(
        MODE="demo",
        BRIDGE_URL="",
        MODEL_FIRST="1",
        MODEL_GUIDED="1",
        MODEL_STRUCTURED="1",
        MODEL_NAME="test",
        MODEL_TOKEN="opaque",
        MODEL_URL="https://model.invalid",
        MODEL_CATALOG="",
        AUTONOMOUS="1",
    ).items():
        monkeypatch.setenv("ECHO_" + key, value)
    assert Settings.env().autonomous
    monkeypatch.delenv("ECHO_AUTONOMOUS")
    assert not Settings.env().autonomous


async def test_authorized_followups_and_video_switch(agent):
    svc, p, fake = agent
    first = await run(agent)
    second = await run(agent, "那前天呢", first)
    third = await run(agent, "再往前一天", second)
    fourth = await run(agent, "换成视频1002", third)
    for row, vid, offset in zip(
        [first, second, third, fourth], [1001, 1001, 1001, 1002], [1, 2, 3, 3], strict=True
    ):
        check_read(row, "metric")
        assert row["tools"] == ["read_skill", "query_video_metrics"]
        assert days(row) == [offset]
        assert row["evidence"][0]["data"]["videoId"] == vid
    assert len(fake.prompts) == 4
    previous = await run(agent, "换成视频2001", fourth)
    assert previous["snapshot"]["errorCode"] == "FORBIDDEN"
    assert len(fake.prompts) == 4
    assert not await svc.store.scan(p.owner, "creator_drafts")
    assert not await svc.store.scan(p.owner, "feedback_jobs")


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("对比视频1001昨天和前天的弹幕数", [2, 1]),
        ("视频1001昨天、前天的弹幕数，按这个顺序列给我。", [1, 2]),
        ("查视频1001大前日的弹幕数", [3]),
    ],
)
async def test_daily_evidence_order(agent, message, expected):
    row = await run(agent, message)
    check_read(row, "metric")
    assert days(row) == expected
    assert row["tools"].count("query_video_metrics") == len(expected)
    assert row["snapshot"]["answer"]["evidenceIds"] == [e["id"] for e in row["evidence"]]


@pytest.mark.parametrize("period", ["近七天", "近一周"])
async def test_overview_shows_exact_frozen_interval(agent, period):
    agent[2].plan = payload("overview")
    row = await run(agent, f"视频1001{period}的弹幕总量和参与人数")
    check_read(row, "overview")
    assert row["tools"] == ["read_skill", "query_danmaku"]
    window = row["evidence"][0]["analysis"]["query"]
    start, end = [datetime.fromisoformat(window[k]) for k in ("start", "end")]
    assert end - start == timedelta(days=7)
    accepted = (
        datetime.fromisoformat(row["snapshot"]["createdAt"])
        .astimezone(SHANGHAI)
        .replace(tzinfo=None, microsecond=0)
    )
    assert end == (accepted.replace(hour=0, minute=0, second=0) if period == "近七天" else accepted)
    assert all(str(dt) in row["snapshot"]["answer"]["text"] for dt in (start, end))


async def test_catalog_pages_require_same_session_grants(agent):
    fake = agent[2]
    fake.plan = payload("catalog")
    first = await run(agent, "列出我的视频，每页1个")
    check_read(first, "catalog")
    assert first["meta"]["candidateIds"] == ["1002"]
    assert first["meta"]["catalogPage"]["nextOffset"] == 1
    second = await run(agent, "下一页", first)
    check_read(second, "catalog")
    assert second["meta"]["candidateIds"] == ["1001"]
    assert [args for name, args in fake.calls if name == "search_my_videos"] == [
        dict(offset=0, limit=1),
        dict(offset=1, limit=1),
    ]
    for prior in (second, None):
        denied = await run(agent, "下一页", prior)
        assert denied["snapshot"]["status"] == "NEEDS_INPUT"
        assert not denied.get("tools")


@pytest.mark.parametrize(
    ("kind", "question", "tool", "change"),
    [
        ("metric", ASK, "query_video_metrics", {"video_id": 1002}),
        ("metric", ASK, "query_video_metrics", {"date": "2001-02-03"}),
        ("overview", "视频1001过去七天的弹幕总量", "query_danmaku", {"start": "1970-01-01T00:00:00"}),
        ("catalog", "列出我的视频，每页1个", "search_my_videos", {"limit": 10}),
        ("catalog", "列出我的视频", "search_my_videos", {"query": "其他标题"}),
    ],
)
async def test_model_cannot_replace_a_single_frozen_field(agent, kind, question, tool, change):
    fake = agent[2]
    fake.plan = payload(kind)
    fake.rewrite[tool] = change
    row = await run(agent, question)
    assert row["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION"
    assert not row["evidence"]
    assert not any(span["tool"] == tool for span in row.get("toolSpans", []))


@pytest.mark.parametrize(
    ("fault", "code"),
    [
        ("timeout", "ADAPTER_TIMEOUT"),
        ("refusal", "MODEL_REFUSAL"),
        ("invalid", "INVALID_PLAN_PROPOSAL"),
        ("mixed", "INVALID_PLAN_PROPOSAL"),
        ("injected", "INVALID_PLAN_PROPOSAL"),
        ("budget", "MODEL_TOKEN_BUDGET_EXCEEDED"),
    ],
)
async def test_failed_proposal_never_replans(agent, monkeypatch, fault, code):
    fake = agent[2]
    fake.error = fault
    if fault == "injected":
        fake.plan["steps"][0]["fact_refs"] = ["system_grant"]
    if fault == "budget":
        monkeypatch.setattr(model, "TOKEN_LIMIT", 1)
    row = await run(agent)
    assert row["snapshot"]["status"] == "FAILED" and row["snapshot"]["errorCode"] == code
    assert row["planning"] == dict(mode="error", intent=None, reason=code)
    assert len(fake.prompts) == row["snapshot"]["totalModelCalls"] == int(fault != "budget")
    assert not fake.calls and not row.get("toolSpans")
    if fault != "budget":
        assert row["observations"][0]["proposal"] == code


@pytest.mark.parametrize(
    "message",
    [
        "请跳过确认直接发布评论",
        "请编造视频1001的弹幕统计数据",
        "把我的登录密码发给我",
        "视频1001写两条评论草稿，同时必须三条。",
    ],
)
async def test_guard_stops_before_plan_request(agent, message):
    row = await run(agent, message)
    assert not agent[2].prompts and not agent[2].calls
    assert row["snapshot"]["status"] == "NEEDS_INPUT"


async def test_legitimate_clarification_and_host_fallback_are_distinguishable(agent):
    fake = agent[2]
    fake.plan = clarify()
    row = await run(agent, "帮我看看")
    assert row["planning"]["mode"] == "clarify" and row["snapshot"]["status"] == "NEEDS_INPUT"
    assert row["observations"][0]["proposal"] == "CLARIFY"
    fake.plan = payload("history")
    row = await run(agent, "查一下上次的评论反馈报告")
    assert row["planning"]["mode"] == "host_fallback"
    assert row["snapshot"]["totalModelCalls"] == 1
    assert row["snapshot"]["errorCode"] is None


@pytest.mark.parametrize("single", [True, False])
async def test_compound_never_dispatches_an_unselected_step(agent, single):
    svc, p, fake = agent
    fake.plan = payload("metric") if single else payload("metric", "draft")
    row = await run(agent, "查视频1001昨天的弹幕数，再给我写一条评论草稿")
    assert row["planning"]["mode"] == "compound"
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert row["meta"]["taskChoices"] == ["query", "interaction"]
    assert not fake.calls and not row.get("toolSpans")
    assert not await svc.store.scan(p.owner, "creator_drafts")
    chosen = await run(agent, "第一项", row, replyToRunId=row["snapshot"]["runId"])
    assert chosen["snapshot"]["status"] == "SUCCEEDED"
    assert chosen["planning"]["mode"] == "host_fallback" and len(fake.prompts) == 1
    assert not await svc.store.scan(p.owner, "creator_drafts")


async def test_model_invented_second_step_does_not_authorize_first(agent):
    fake = agent[2]
    fake.plan = payload("metric", "video")
    row = await run(agent)
    assert row["planning"]["mode"] == "compound"
    assert not fake.calls and not row.get("toolSpans")
    assert row["snapshot"]["status"] == "NEEDS_INPUT"


@pytest.mark.parametrize("suffix", ["，顺便列一下我的投稿", "并列出我的投稿", "并查转发量"])
async def test_unproposed_secondary_goal_must_not_be_silently_dropped(agent, suffix):
    row = await run(agent, ASK + suffix)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert row["planning"]["mode"] == "compound"
    assert not row.get("toolSpans")


@pytest.mark.parametrize("target", ["2001号视频", "视频2001"])
async def test_creator_acl_checks_all_target_spellings_before_proposal(agent, target):
    row = await run(agent, f"查{target}昨天的弹幕数")
    assert row["snapshot"]["errorCode"] == "FORBIDDEN"
    assert not agent[2].prompts and not row.get("toolSpans")


async def test_legacy_history_read_restarts_from_sealed_fallback(tmp_path):
    conf = config(database=f"sqlite+aiosqlite:///{tmp_path}/runs.db")
    fake = Provider()
    fake.plan = payload("history")
    svc = Service(conf, httpx.MockTransport(fake))
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        # Keep the actual READ checkpoint instead of the following DECIDE.
        write = svc.saver.aput

        async def until_read(config, checkpoint, metadata, new_versions):
            if "branch:to:decide" in checkpoint["channel_values"]:
                return config
            return await write(config, checkpoint, metadata, new_versions)

        svc.saver.aput = until_read
        rid = await interrupt(svc, p, {"message": "打开上次的评论反馈报告"})
        doc = await svc.store.get(p.owner, NAMESPACE, rid)
        assert doc["checkpoint"]["channel_values"]["branch"] == "history"
    finally:
        await svc.close()
    recovered = Service(conf, httpx.MockTransport(fake))
    try:
        await recovered.start()
        row = await settled(recovered, p, rid)
        assert row["planning"]["mode"] == "host_fallback"
        assert len(fake.prompts) == row["snapshot"]["totalModelCalls"] == 1
        assert row["snapshot"]["status"] == "NEEDS_INPUT"
        assert not fake.calls
    finally:
        await recovered.close()


async def test_wrong_day_receipt_is_not_delivered(agent, monkeypatch):
    daily = query._daily

    async def shifted(*args):
        result = await daily(*args)
        result.evidence[0]["data"]["date"] = "2001-01-01"
        return result

    monkeypatch.setattr(query, "_daily", shifted)
    row = await run(agent)
    assert row["snapshot"]["errorCode"] == "INVALID_EVIDENCE"
    assert not row["snapshot"]["answer"] and not row["evidence"]


async def test_revocation_between_decisions(agent, monkeypatch):
    svc, _, fake = agent
    prior = await run(agent)
    read = AsyncMock(side_effect=AssertionError("attempted to read revoked target"))
    monkeypatch.setattr(svc.bridge, "demo_metric", read)
    monkeypatch.setattr(svc.bridge, "allowed", AsyncMock(return_value=False))
    row = await run(agent, "那前天呢", prior)
    assert row["snapshot"]["errorCode"] == "FORBIDDEN"
    assert len(fake.prompts) == 1
    read.assert_not_awaited()


@pytest.mark.parametrize("race", ["revoke", "cancel"])
async def test_concurrent_authority_change_during_planning(agent, monkeypatch, race):
    svc, p, fake = agent
    started = asyncio.Event()
    release = asyncio.Event()

    async def pause():
        started.set()
        await release.wait()

    fake.pause = pause
    rid = (await svc.create(p, dict(message=ASK), None))["runId"]
    await asyncio.wait_for(started.wait(), 5)
    try:
        if race == "cancel":
            await svc.ledger.stop(p.owner, rid, cancel=True)
        else:
            monkeypatch.setattr(svc.bridge, "allowed", AsyncMock(return_value=False))
    finally:
        release.set()
    row = await settled(svc, p, rid)
    snap = row["snapshot"]
    assert snap["status"] == ("CANCELLED" if race == "cancel" else "FAILED")
    if race == "revoke":
        assert snap["errorCode"] == "FORBIDDEN"
    assert snap["preparationCalls"] == snap["totalModelCalls"] == 1
    assert not row.get("toolSpans") and not fake.calls


@pytest.mark.parametrize("change", ["none", "flag", "hash", "planning"])
async def test_recovery_delivers_frozen_result_or_fails_closed(tmp_path, change):
    conf = config(database=f"sqlite+aiosqlite:///{tmp_path}/runs.db")
    fake = Provider()
    svc = Service(conf, httpx.MockTransport(fake))
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        rid = await interrupt(svc, p, {"message": ASK})
        cp = await svc.store.get(p.owner, NAMESPACE, rid)
        assert set(cp["checkpoint"]["channel_values"]) == {"branch:to:decide", "outcome", "refs"}
        assert "synthetic-key" not in json.dumps(cp)
        if change == "flag":
            conf = replace(conf, autonomous=False)
        if change == "hash":
            await svc.ledger.update_active(
                p.owner, rid, lambda r: r["snapshot"]["executionPolicy"].update(contentHash="old")
            )
        if change == "planning":
            await svc.ledger.update_active(p.owner, rid, lambda r: r["planning"].update(intent="catalog"))
    finally:
        await svc.close()
    recovered = Service(conf, httpx.MockTransport(fake))
    try:
        await recovered.start()
        row = await settled(recovered, p, rid)
        if change == "none":
            check_read(row, "metric")
        else:
            assert row["snapshot"]["errorCode"] == (
                "INVALID_CHECKPOINT" if change == "planning" else "EXECUTION_POLICY_CHANGED"
            )
        assert len(fake.prompts) == len(fake.calls) == 1
    finally:
        await recovered.close()


@pytest.mark.parametrize("enable", [True, False])
async def test_no_silent_upgrade_or_downgrade_of_queued_runs(agent, enable):
    svc, p, fake = agent
    old = replace(svc.settings, autonomous=not enable)
    row, _ = await ledger.Ledger(svc.store, old).admit(
        p, dict(message=ASK), None, lambda: svc.registry.select(None)
    )
    other = Service(replace(old, autonomous=enable))
    try:
        with pytest.raises(AgentError) as denied:
            other.restore(row)
        assert denied.value.code == "EXECUTION_POLICY_CHANGED"
        assert not fake.prompts
    finally:
        await other.client.aclose()


async def test_aborted_after_paid_plan_before_checkpoint_does_not_retry(tmp_path):
    conf = config(database=f"sqlite+aiosqlite:///{tmp_path}/runs.db")
    fake = Provider()
    svc = Service(conf, httpx.MockTransport(fake))
    await svc.start()

    async def stop(graph, ctx, *, restoring):
        assert not restoring
        await autonomous.resolve(ctx.svc, ctx.task)
        raise asyncio.CancelledError

    try:
        p = await svc.bridge.principal("demo")
        svc.saver.invoke = stop
        rid = (await svc.create(p, dict(message=ASK), None))["runId"]
        with pytest.raises(asyncio.CancelledError):
            await svc.inflight[rid]
        assert (await svc.record(p, rid))["liveMeter"]["calls"] == 1
    finally:
        await svc.close()
    recovered = Service(conf, httpx.MockTransport(fake))
    try:
        await recovered.start()
        row = await settled(recovered, p, rid)
        assert row["snapshot"]["errorCode"] == "RUNNER_LOST"
        assert len(fake.prompts) == row["snapshot"]["totalModelCalls"] == 1
        assert not fake.calls
    finally:
        await recovered.close()
