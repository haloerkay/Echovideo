"""Local protocol and recovery checks. Never contacts a model or the website."""

import asyncio
import json
from dataclasses import replace
from unittest.mock import AsyncMock

import httpx
import pytest
from test_autonomous_v1 import ASK, Provider, config, days, run
from test_checkpoints_v6 import NAMESPACE, interrupt, settled
from test_plan_proposal import clarify, payload, task, wire

from echoagent import (
    catalog,
    checkpoints,
    ledger,
    model,
    preparation,
    telemetry,
    trace_metrics,
)
from echoagent import joint_recognition as joint
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service
from echoagent.task_view import ADAPTIVE_VERSION, AUTONOMOUS_VERSION, JOINT_VERSION


def options(**kw):
    return config(adaptive_preparation=True, joint_recognition=True, **kw)


def selection(**changes):
    return {"primary": "metric", "plan": payload(), "emotion": "NEUTRAL", **changes}


class Local(Provider):
    def __init__(self):
        super().__init__()
        self.responses = []
        self.steps = []
        self.cost = 37
        self.envelope = {}
        self.extra = {}
        self.finish = "stop"

    async def __call__(self, request):
        data = json.loads(request.content)
        if "response_format" not in data:
            self.steps.append(data["messages"])
            return await super().__call__(request)
        fmt = data["response_format"]["json_schema"]
        assert fmt["name"] == "joint_v1" and fmt["strict"] and not data["stream"]
        assert "tools" not in data and "tool_choice" not in data
        self.prompts.append(data["messages"])
        if self.pause:
            await self.pause()
        response = self.responses.pop(0) if self.responses else selection()
        if isinstance(response, Exception):
            raise response
        msg = wire(response) if not isinstance(response, str) else {"role": "assistant", "content": response}
        choice = dict(message={**msg, **self.extra}, finish_reason=self.finish)
        body = dict(choices=[choice], usage=dict(total_tokens=self.cost), **self.envelope)
        return httpx.Response(200, json=body)


@pytest.fixture
async def agent():
    fake = Local()
    svc = Service(options(), httpx.MockTransport(fake))
    await svc.start()
    try:
        yield svc, await svc.bridge.principal("demo"), fake
    finally:
        await svc.close()


@pytest.mark.parametrize(
    "changes",
    [
        {"joint_recognition": True},
        {"adaptive_preparation": "1"},
        {"joint_recognition": 1},
        {"joint_recognition": True, "adaptive_preparation": True},
    ],
)
def test_requires_explicit_dependencies(changes):
    with pytest.raises(ValueError):
        Settings(**changes)


def test_environment_and_pinned_policies(monkeypatch):
    assert not Settings().adaptive_preparation and not Settings().joint_recognition
    for flag in (
        "ADAPTIVE_PREPARATION",
        "JOINT_RECOGNITION",
        "AUTONOMOUS",
        "MODEL_STRUCTURED",
        "MODEL_GUIDED",
        "MODEL_FIRST",
    ):
        monkeypatch.setenv("ECHO_" + flag, "1")
    for key, value in (
        ("MODEL_URL", "https://local.invalid"),
        ("MODEL_NAME", "local"),
        ("MODEL_TOKEN", "dummy"),
    ):
        monkeypatch.setenv("ECHO_" + key, value)
    current = Settings.env()
    assert current.joint_recognition and current.adaptive_preparation
    cases = (
        Settings(),
        config(),
        Settings(adaptive_preparation=True),
        config(adaptive_preparation=True),
        current,
    )
    policies = [ledger.policy(c, None, None, None) for c in cases]
    assert len({p["contentHash"] for p in policies}) == len(cases)
    assert [p["semanticsVersion"] for p in policies] == [
        "echovideo-python-v9",
        AUTONOMOUS_VERSION,
        ADAPTIVE_VERSION,
        ADAPTIVE_VERSION,
        JOINT_VERSION,
    ]
    assert policies[-1]["foreground"]["jointRecognition"]["repairLimit"] == 1


def test_registry_and_schema(monkeypatch):
    prep = preparation.prepare(task())
    messages, schema = joint.request(prep)
    root = schema["json_schema"]["schema"]
    assert root["additionalProperties"] is False
    assert set(root["required"]) == {"primary", "plan", "emotion"}
    assert root["properties"]["plan"]["properties"]["steps"]["items"]["$ref"] == "#/$defs/ProposalStep"
    assert root["$defs"]["ProposalStep"]["additionalProperties"] is False
    candidates = json.loads(messages[1]["content"])["candidates"]
    assert tuple(c["id"] for c in candidates) == prep.candidates.intents
    assert len(candidates) == 13
    assert all(c["goal"] and c["boundary"] and "conditions" in c for c in candidates)
    for secret in ("website-token", "user01", "query_video_metrics", "sourceVersion", "grant"):
        assert secret not in json.dumps(messages)
    monkeypatch.delitem(catalog.SKILLS, "video-content")
    with pytest.raises(AgentError, match="TOOL_NOT_AVAILABLE"):
        joint.request(prep)


async def test_exact_faq_and_explicit_topic_reset(agent, monkeypatch):
    svc, _, fake = agent
    prior = await run(agent)
    monkeypatch.setattr(svc.bridge, "require", AsyncMock(side_effect=AgentError("FORBIDDEN", 403)))
    row = await run(agent, "换一个话题，我需要帮助", prior)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert len(fake.prompts) == 2
    assert not any(f["source"] == "history" for f in json.loads(fake.prompts[-1][1]["content"])["facts"])
    svc.bridge.require.assert_not_called()
    faq = await run(agent, "你能做什么？")
    assert faq["snapshot"]["route"] == "FAQ" and not faq["snapshot"]["totalModelCalls"]
    assert faq["planning"]["reason"] == "exact"


async def test_changed_target_hides_prior_facts_without_dropping_candidates(agent):
    _, _, fake = agent
    row = await run(agent)
    next_row = await run(agent, "查视频1002昨天的弹幕数", row)
    assert next_row["snapshot"]["status"] == "SUCCEEDED"
    body = json.loads(fake.prompts[1][1]["content"])
    assert all(not f["ref"].startswith("history_") for f in body["facts"])
    assert len(body["candidates"]) == 13


async def test_targeted_clarification_and_pinned_reply(agent):
    _, _, fake = agent
    fake.responses = [selection(plan=clarify())]
    ask = await run(agent, "查昨天的弹幕数")
    assert ask["snapshot"]["status"] == "NEEDS_INPUT"
    assert "视频编号" in str(ask["snapshot"]["clarification"])
    assert not fake.calls
    reply = await run(agent, "视频1001", ask, replyToRunId=ask["snapshot"]["runId"])
    assert reply["snapshot"]["status"] == "SUCCEEDED"
    assert days(reply) == [1]


@pytest.mark.parametrize(
    "missing",
    [
        "video",
        "date",
        "range",
        "playback",
        "sources",
        "kind",
        "count",
        "target",
        "intent",
        "history",
        "version",
    ],
)
def test_questions_are_host_templates(missing):
    plan = dict(clarify(), missing=[missing])
    result = joint.parse(wire(selection(plan=plan)), preparation.prepare(task()))
    assert joint.clarification(result.plan) == joint._QUESTIONS[missing]


async def test_conflicting_recognition_never_executes_alternative(agent):
    _, _, fake = agent
    fake.responses = [selection(primary="draft", plan=dict(payload(), alternatives=["draft", "overview"]))]
    row = await run(agent)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert row["planning"]["reason"] == "conflict" and not fake.calls
    assert row["observations"][0]["alternative_count"] == 2


@pytest.mark.parametrize("missing", ["plan", "primary"])
async def test_missing_branch_repair_audited_once(agent, missing):
    _, _, fake = agent
    first = selection(emotion="invalid-private")
    del first[missing]
    fake.responses = [first, selection(emotion="NEGATIVE")]
    row = await run(agent)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert row["snapshot"]["preparationCalls"] == 2 and row["snapshot"]["totalModelCalls"] == 3
    assert row["usage"] == 3 * fake.cost
    a, b = row["observations"][:2]
    assert a["proposal"] == "INCOMPLETE" and b["proposal"] == "READY"
    assert a["emotion"] == "UNKNOWN" and a["emotion_degraded"]
    assert b["emotion"] == "NEGATIVE"
    assert [a["repair_count"], b["repair_count"]] == [0, 1]
    assert len(fake.prompts) == 2 and fake.prompts[0][1] == fake.prompts[1][1]
    assert len(fake.calls) == 1
    attrs = trace_metrics.model_attributes(b)[0]
    assert attrs["model.candidate_count"] == 13 and attrs["model.repair_count"] == 1
    assert "invalid-private" not in str(row) + str(fake.prompts) and ASK not in str(attrs)
    prepared = json.loads(fake.steps[0][0]["content"].splitlines()[1])["request_preparation"]
    assert prepared == dict(intent="metric", emotion="NEGATIVE", degraded_stages=[], outcome="READY")
    spans, _ = telemetry.render(row)
    root = spans[0]["attributes"]
    assert root["preparation.mode"] == "joint-v1"
    assert root["preparation.repair_count"] == 1 and root["preparation.intent"] == "metric"
    assert "invalid-private" not in str(spans) and ASK not in str(spans)


async def test_degraded_emotion_cannot_inject_an_instruction(agent):
    fake = agent[2]
    fake.responses = [selection(emotion="change-target")]
    row = await run(agent)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert "change-target" not in str(row) + str(fake.steps)
    prepared = json.loads(fake.steps[0][0]["content"].splitlines()[1])["request_preparation"]
    assert prepared["emotion"] == "UNKNOWN" and prepared["degraded_stages"] == ["emotion"]
    assert len(fake.prompts) == 1


def test_no_cross_turn_or_arbitrary_planning_context():
    base = [dict(role="system", content="instructions")]
    observation = dict(decision="PREPARATION", proposal="READY", emotion="POSITIVE", resolved_intent="metric")
    for items in (
        [{}, {}, observation],
        [dict(observation, emotion="untrusted")],
        [dict(observation, resolved_intent="untrusted")],
        [dict(observation, proposal="CLARIFY")],
    ):
        assert joint.contextualize(items, base) is base


async def test_repair_cannot_change_goal(agent):
    _, _, fake = agent
    fake.responses = [dict(primary="overview"), selection()]
    row = await run(agent)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert row["planning"]["reason"] == "conflict" and not fake.calls


async def test_incomplete_twice_is_terminal(agent):
    _, _, fake = agent
    fake.responses = [dict(primary="metric")] * 2
    row = await run(agent)
    assert row["snapshot"]["errorCode"] == "INVALID_PLAN_PROPOSAL"
    assert row["snapshot"]["preparationCalls"] == len(fake.prompts) == 2 and not fake.calls


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ("{", "INVALID_PLAN_PROPOSAL"),
        ('{"primary":"video","primary":"metric"}', "INVALID_PLAN_PROPOSAL"),
        ('{"primary":"metric","plan":{"intent":"metric","intent":"video"}}', "INVALID_PLAN_PROPOSAL"),
        (dict(plan=payload(), grant=True), "INVALID_PLAN_PROPOSAL"),
        (dict(plan=payload(), tool_calls=[]), "INVALID_PLAN_PROPOSAL"),
        (dict(primary="publish"), "INVALID_PLAN_PROPOSAL"),
        (dict(primary="metric", emotion={"authorization": "no"}), "INVALID_PLAN_PROPOSAL"),
        (dict(plan=payload("publish")), "INVALID_PLAN_PROPOSAL"),
        (
            dict(plan=dict(payload(), steps=[dict(payload()["steps"][0], fact_refs=["unbound"])])),
            "INVALID_PLAN_PROPOSAL",
        ),
        (dict(plan=dict(payload(), owner="other")), "INVALID_PLAN_PROPOSAL"),
        (dict(primary=None, plan=payload()), "INVALID_PLAN_PROPOSAL"),
        (httpx.ReadTimeout("synthetic"), "ADAPTER_TIMEOUT"),
    ],
)
async def test_denials_never_allow_retry(agent, data, expected):
    _, _, fake = agent
    fake.responses = [data]
    row = await run(agent)
    assert row["snapshot"]["errorCode"] == expected
    assert len(fake.prompts) == 1 and not fake.calls


@pytest.mark.parametrize(
    ("key", "value", "code"),
    [
        ("extra", {"refusal": "no"}, "MODEL_REFUSAL"),
        ("extra", {"refusal": []}, "MODEL_REFUSAL"),
        ("envelope", {"refusal": False}, "MODEL_REFUSAL"),
        ("envelope", {"refusal": "no"}, "MODEL_REFUSAL"),
        ("finish", "content_filter", "MODEL_REFUSAL"),
        ("finish", "length", "INVALID_PLAN_PROPOSAL"),
        ("extra", {"tool_calls": []}, "INVALID_PLAN_PROPOSAL"),
        ("envelope", {"tool_calls": []}, "INVALID_PLAN_PROPOSAL"),
    ],
)
async def test_non_stop_and_mixed_envelopes(agent, key, value, code):
    fake = agent[2]
    setattr(fake, key, value)
    fake.responses = [dict(primary="metric")]
    row = await run(agent)
    assert row["snapshot"]["errorCode"] == code and not fake.calls and len(fake.prompts) == 1


@pytest.mark.parametrize(
    ("text", "primary", "prompt"),
    [
        ("查昨天的弹幕数", "metric", "视频编号"),
        ("查视频1001的弹幕条数", "metric", "自然日"),
        ("看一下视频1001的画面", "video", "播放"),
        ("请转写视频1001的对白", "transcript", "播放"),
        ("请为视频1001准备评论草稿", "draft", "条数"),
    ],
)
async def test_missing_host_condition_preempts_repair(agent, text, primary, prompt):
    fake = agent[2]
    fake.responses = [dict(primary=primary)]
    row = await run(agent, text)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert prompt in str(row["snapshot"]["clarification"])
    assert not fake.calls and len(fake.prompts) == 1


@pytest.mark.parametrize(
    "example",
    [
        "sk-" + "example" * 3,
        "eyJ" + "synthetic" * 2 + ".test.fixture",
        "https://example.invalid/?signature=local-example",
        "-----BEGIN EXAMPLE PRIVATE KEY-----",
    ],
)
async def test_private_message_never_reaches_joint_recognition(agent, example):
    row = await run(agent, "帮忙看看" + example)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not agent[2].calls and not agent[2].prompts


@pytest.mark.parametrize("limit", ["calls", "tokens"])
async def test_low_headroom_stops_repair(agent, monkeypatch, limit):
    _, _, fake = agent
    if limit == "calls":
        monkeypatch.setattr(model, "MAX_CALLS", 2)
    if limit == "tokens":
        fake.cost = 31000
    fake.responses = [dict(primary="metric")]
    row = await run(agent)
    assert row["snapshot"]["errorCode"] == "INVALID_PLAN_PROPOSAL"
    assert not fake.calls and len(fake.prompts) == 1


async def test_revocation_during_repair(agent, monkeypatch):
    svc, _, fake = agent

    async def revoke():
        monkeypatch.setattr(svc.bridge, "require", AsyncMock(side_effect=AgentError("FORBIDDEN", 403)))

    fake.pause = revoke
    fake.responses = [dict(primary="metric")]
    row = await run(agent)
    assert row["snapshot"]["errorCode"] == "FORBIDDEN" and not fake.calls and len(fake.prompts) == 1
    assert row["observations"][-1]["dispatched"] is False


@pytest.mark.parametrize("changed_owner", [False, True])
async def test_targetless_repair_checks_identity_after_reservation(agent, monkeypatch, changed_owner):
    svc, p, fake = agent

    async def expire():
        principal = AsyncMock(
            return_value=replace(p, tenant="other"),
            side_effect=None if changed_owner else AgentError("UNAUTHORIZED", 401),
        )
        monkeypatch.setattr(svc.bridge, "principal", principal)

    fake.pause = expire
    fake.responses = [dict(primary="catalog")]
    row = await run(agent, "搜索我的视频")
    assert row["snapshot"]["errorCode"] == ("FORBIDDEN" if changed_owner else "UNAUTHORIZED")
    assert len(fake.prompts) == 1 and not fake.calls
    assert row["observations"][-1]["dispatched"] is False
    assert row["observations"][-1]["state"] == "NOT_DISPATCHED"
    assert row["usage"] == fake.cost


async def test_usage_lock_includes_both_attempts(agent):
    svc, _, fake = agent
    blocked = []

    async def inspect_meter():
        with pytest.raises(AgentError, match="PLAN_BUDGET_BUSY"):
            await svc.model.invoke([])
        blocked.append(model.usage.get().calls)
        await asyncio.sleep(0)

    fake.pause = inspect_meter
    fake.responses = [dict(primary="metric")]
    row = await run(agent)
    assert blocked == [1, 2] and row["snapshot"]["status"] == "SUCCEEDED"


@pytest.mark.parametrize("changed", [False, True])
async def test_restart_after_repair_never_repeats_model(tmp_path, changed):
    conf = options(database=f"sqlite+aiosqlite:///{tmp_path}/restart.db")
    fake = Local()
    fake.responses = [dict(primary="history"), selection(primary="history", plan=payload("history"))]
    svc = Service(conf, httpx.MockTransport(fake))
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        write = svc.saver.aput

        async def before_decide(config, checkpoint, metadata, new_versions):
            if "branch:to:decide" in checkpoint["channel_values"]:
                return config
            return await write(config, checkpoint, metadata, new_versions)

        svc.saver.aput = before_decide
        rid = await interrupt(svc, p, {"message": "打开上次的评论反馈报告"})
        doc = await svc.store.get(p.owner, NAMESPACE, rid)
        assert doc["checkpoint"]["channel_values"]["branch"] == "history"
        pending = await svc.record(p, rid)
        assert checkpoints._sealed_fallback(pending)
        pending["liveMeter"]["observations"][0]["proposal"] = "FAILED"
        assert not checkpoints._sealed_fallback(pending)
    finally:
        await svc.close()
    restored = Service(replace(conf, joint_recognition=not changed), httpx.MockTransport(fake))
    try:
        await restored.start()
        row = await settled(restored, p, rid)
        if changed:
            assert row["snapshot"]["errorCode"] == "EXECUTION_POLICY_CHANGED"
        else:
            assert row["snapshot"]["status"] == "NEEDS_INPUT"
        assert len(fake.prompts) == row["snapshot"]["totalModelCalls"] == 2
        assert not fake.calls
    finally:
        await restored.close()


@pytest.mark.parametrize(
    ("question", "order", "attempts"),
    [
        ("对比视频1001昨天和前天的弹幕数", [2, 1], [0, 1, 0]),
        ("视频1001昨天、前天的弹幕数，按这个顺序列给我。", [1, 2], [0, 0, 1]),
        ("对比视频1001昨天和前天的弹幕数，降序", [1, 2], [0, 0, 1]),
    ],
)
async def test_replan_independent_read_and_deliver_in_original_order(
    agent, monkeypatch, question, order, attempts
):
    svc, _, fake = agent
    original = svc.bridge.demo_metric
    observed = []

    async def once(day):
        observed.append(day)
        if len(observed) == 1:
            raise AgentError("BUSINESS_TIMEOUT")
        return await original(day)

    monkeypatch.setattr(svc.bridge, "demo_metric", once)
    row = await run(agent, question)
    assert row["snapshot"]["status"] == "SUCCEEDED", row["snapshot"]["errorCode"]
    assert days(row) == order
    assert observed == [row["evidence"][i]["data"]["date"] for i in attempts]
    assert "已核实" in fake.steps[2][0]["content"] and len(fake.steps[2]) == 2
    assert all("evidence_id" not in str(step) for step in fake.steps)


@pytest.mark.parametrize(
    ("error", "limit"),
    [
        ("TOOL_TEMPORARY_ERROR", 3),
        ("TOOL_CALL_TIMEOUT", 3),
        ("BUSINESS_TIMEOUT", 3),
        ("FORBIDDEN", 1),
        ("INVALID_EVIDENCE", 1),
        ("OPERATION_RESULT_UNKNOWN", 1),
    ],
)
async def test_no_loop_across_alternating_days(agent, monkeypatch, error, limit):
    svc, _, _ = agent
    mock = AsyncMock(side_effect=AgentError(error))
    monkeypatch.setattr(svc.bridge, "demo_metric", mock)
    row = await run(agent, "对比视频1001昨天和前天的弹幕数")
    assert row["snapshot"]["errorCode"] == ("TOOL_FAILURE_LIMIT" if limit == 3 else error)
    assert not row["evidence"] and mock.await_count == limit


async def test_date_outside_new_step_never_reaches_bridge(agent, monkeypatch):
    svc, _, fake = agent

    async def fail(day):
        fake.rewrite["query_video_metrics"] = {"date": day}
        raise AgentError("BUSINESS_TIMEOUT")

    mock = AsyncMock(side_effect=fail)
    monkeypatch.setattr(svc.bridge, "demo_metric", mock)
    row = await run(agent, "对比视频1001昨天和前天的弹幕数")
    assert row["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION"
    assert not row["evidence"] and mock.await_count == 1
