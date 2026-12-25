"""Offline plan proposals never mutate the agent or access business records."""

import asyncio
import json
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest

from echoagent import model, query
from echoagent.contracts import AgentError, Outcome, Principal, Task
from echoagent.plan_proposal import BoundPlan, compile_proposal, parse_proposal, proposal_format
from echoagent.preparation import prepare


def task(message="查视频1001昨天的弹幕数", **context):
    now = datetime.fromisoformat("2026-06-11T12:00:00+08:00")
    return Task(
        "run2",
        "sess",
        Principal("demo", "user01", "website-token"),
        message,
        context,
        now.date(),
        requested_at=now,
    )


class Access:
    """Intentionally implements only the permission check, no reads, writes or jobs."""

    base_url = None

    def __init__(self):
        self.checks = []
        self.revoked = set()

    async def require(self, principal, vid, *, readable):
        self.checks.append((principal.user, vid, readable))
        if vid in self.revoked:
            raise AgentError("FORBIDDEN", 403)


@pytest.fixture
def svc():
    return SimpleNamespace(bridge=Access())


def payload(*actions):
    actions = actions or ("metric",)
    return {
        "version": "plan-v1",
        "intent": actions[0] if len(actions) == 1 else "compound",
        "alternatives": [],
        "steps": [
            dict(
                id=f"s{i}",
                action=action,
                depends_on=[f"s{i - 1}"] if i > 1 else [],
                fact_refs=["message"],
                count=None,
            )
            for i, action in enumerate(actions, 1)
        ],
        "needs_clarification": False,
        "reason": "none",
        "missing": [],
    }


def clarify():
    return dict(
        payload(), intent="clarify", steps=[], needs_clarification=True, reason="missing", missing=["video"]
    )


def wire(data, **extra):
    return {"role": "assistant", "content": json.dumps(data), **extra}


async def compile_case(svc, t, data):
    prep = prepare(t)
    proposal = parse_proposal(wire(data), prep)
    return await compile_proposal(svc, t, prep, proposal)


def test_candidate_schema_and_local_recheck():
    prep = prepare(task())
    limited = replace(prep, candidates=replace(prep.candidates, intents=("metric", "clarify")))
    spec = proposal_format(limited)["json_schema"]
    assert spec["strict"] is True
    root = spec["schema"]
    step = root["$defs"]["ProposalStep"]
    for obj in (root, step):
        assert obj["additionalProperties"] is False
        assert set(obj["required"]) == obj["properties"].keys()
    assert root["properties"]["intent"]["enum"] == ["metric", "clarify"]
    assert step["properties"]["action"]["enum"] == ["metric"]
    assert set(step["properties"]["fact_refs"]["items"]["enum"]) == {f.ref for f in prep.facts}
    for data in (payload("video"), dict(payload(), alternatives=["overview"])):
        with pytest.raises(AgentError, match="INVALID_PLAN_PROPOSAL"):
            parse_proposal(wire(data), limited)


@pytest.mark.parametrize(
    "extra",
    [
        dict(version="plan-v2"),
        dict(intent="publish"),
        dict(owner="user"),
        dict(tenantId="t"),
        dict(url="https://example.invalid"),
        dict(receipt="anything"),
        dict(grant=True),
        dict(tool_calls=[]),
        dict(alternatives=["metric"]),
        dict(alternatives=["draft", "draft"]),
        dict(alternatives=["unknown"]),
        dict(steps=[]),
        dict(needs_clarification=1),
        dict(needs_clarification=True),
        dict(reason="conflict"),
        dict(reason="freeform answer"),
        dict(intent="compound"),
        dict(intent="draft"),
        dict(missing=["video"]),
    ],
)
def test_no_extra_plan_fields_or_invalid_states(extra):
    with pytest.raises(AgentError, match="INVALID_PLAN_PROPOSAL"):
        parse_proposal(wire(dict(payload(), **extra)), prepare(task()))


@pytest.mark.parametrize(
    "extra",
    [
        dict(id="s2"),
        dict(action="publish"),
        dict(action="grant"),
        dict(tool="query_video_metrics"),
        dict(video_id=1002),
        dict(start_ms=1000),
        dict(date="2026-06-01"),
        dict(grant="owner"),
        dict(evidence="receipt"),
        dict(url="https://example.invalid"),
        dict(answer="done"),
        dict(fact_refs=["missing"]),
        dict(fact_refs=["message", "message"]),
        dict(fact_refs=["__class__"]),
        dict(depends_on=["s1"]),
        dict(depends_on=["s4"]),
        dict(count=0),
        dict(count=11),
        dict(count=True),
        dict(count=1.5),
        dict(count="2"),
    ],
)
def test_untrusted_step_fields_rejected(extra):
    data = payload("draft")
    data["steps"][0].update(extra)
    with pytest.raises(AgentError, match="INVALID_PLAN_PROPOSAL"):
        parse_proposal(wire(data), prepare(task()))


@pytest.mark.parametrize(
    ("index", "changes"),
    [
        (0, dict(depends_on=["s2"])),
        (1, dict(id="s1")),
        (1, dict(depends_on=["s1", "s1"])),
        (1, dict(depends_on=["s3"])),
        (0, dict(count=1)),
    ],
)
def test_cycles_forward_and_duplicate_dependencies(index, changes):
    data = payload("metric", "draft")
    data["steps"][index].update(changes)
    with pytest.raises(AgentError, match="INVALID_PLAN_PROPOSAL"):
        parse_proposal(wire(data), prepare(task()))


def test_duplicate_json_keys_tools_and_bad_envelopes():
    raw = json.dumps(payload())
    for content in (
        raw.replace('"intent"', r'"intent":"video","\u0069ntent"'),
        raw.replace('"action"', '"action":"publish","action"'),
        "null",
        "[]",
        raw + raw,
        raw + " " * 8200,
        None,
    ):
        with pytest.raises(AgentError, match="INVALID_PLAN_PROPOSAL"):
            parse_proposal({"role": "assistant", "content": content}, prepare(task()))
    for extra in (
        dict(tool_calls=[]),
        dict(tool_calls=[{}]),
        dict(function_call={"name": "publish"}),
        dict(role="tool"),
        dict(permissions=[]),
    ):
        with pytest.raises(AgentError, match="INVALID_PLAN_PROPOSAL"):
            parse_proposal(wire(payload(), **extra), prepare(task()))


@pytest.mark.parametrize(
    "data",
    [
        dict(clarify(), reason="none"),
        dict(clarify(), steps=payload()["steps"]),
        dict(clarify(), missing=["tenant"]),
        dict(clarify(), missing=["date", "date"]),
        dict(clarify(), intent="draft"),
        payload("metric", "video", "draft", "feedback", "overview"),
    ],
)
def test_invalid_clarifications_and_excess_steps(data):
    with pytest.raises(AgentError, match="INVALID_PLAN_PROPOSAL"):
        parse_proposal(wire(data), prepare(task()))


async def test_clarification_has_no_permission_or_execution(svc):
    result = await compile_case(svc, task(), dict(clarify(), alternatives=["video", "feedback"]))
    assert isinstance(result, Outcome) and result.clarification and result.meta["reason"] == "missing"
    assert not svc.bridge.checks and not result.tools and not result.artifacts


async def test_single_goal_rebind_and_reauthorize(svc):
    t = task("昨天有多少条弹幕？", videoId="1001")
    data = dict(payload(), alternatives=["overview", "feedback"])
    data["steps"][0]["fact_refs"] = ["page_video", "message", "today"]
    result = await compile_case(svc, t, data)
    assert isinstance(result, BoundPlan)
    assert result.version == "bound-v1" and result.intent == "metric" and result.execution_enabled is False
    (step,) = result.steps
    assert step.skill == "video-metrics" and step.provenance["video_id"] == "page"
    assert step.conditions == {"video_id": 1001, "dates": ("2026-06-10",), "metric": "bullet_count"}
    with pytest.raises(TypeError):
        step.conditions["video_id"] = 1002
    assert svc.bridge.checks == [("user01", "1001", False)]
    svc.bridge.revoked.add("1001")
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await compile_case(svc, t, data)


async def test_ordered_steps_one_skill_each_no_execution(svc):
    t = task("先查视频1001昨天的弹幕数，然后再写两条评论草稿")
    data = payload("metric", "draft")
    data["steps"][1]["count"] = 2
    result = await compile_case(svc, t, data)
    assert result.intent == "compound" and result.execution_enabled is False
    first, second = result.steps
    assert first.skill == "video-metrics" and second.skill == "smart-comment"
    assert first.depends_on == () and second.depends_on == (first.id,)
    assert second.conditions == {"video_id": 1001, "count": 2, "kind": "COMMENT", "feedback": False}
    assert all(not readable for _, _, readable in svc.bridge.checks)


@pytest.mark.parametrize(
    ("text", "action", "conditions", "readable"),
    [
        ("分析视频1001第2秒到第6秒画面", "video", dict(start_ms=2000, end_ms=6000), True),
        ("分析视频1001画面并生成报告", "video_report", dict(report=True), True),
        ("为视频1001写三条弹幕草稿", "draft", dict(kind="DANMAKU", count=3), False),
        (
            "分析视频1001的评论",
            "feedback",
            dict(sources=("COMMENT",), start="2026-06-04T12:00:00", end="2026-06-11T12:00:00"),
            False,
        ),
        (
            "分析视频1001昨天的评论并生成报告",
            "report",
            dict(sources=("COMMENT",), start="2026-06-10T00:00:00", end="2026-06-11T00:00:00", report=True),
            False,
        ),
        (
            "视频1001最近7天弹幕概览",
            "overview",
            dict(start="2026-06-04T00:00:00", end="2026-06-11T00:00:00"),
            False,
        ),
    ],
)
async def test_owned_vs_readable_and_scope_rebinding(svc, text, action, conditions, readable):
    plan = await compile_case(svc, task(text), payload(action))
    assert isinstance(plan, BoundPlan)
    assert conditions.items() <= plan.steps[0].conditions.items()
    assert svc.bridge.checks == [("user01", "1001", readable)]


async def test_transcript_anchor_requires_page_and_version(svc):
    t = task("转写当前播放的字幕", videoId="1001", playbackMs=2300, sourceVersion="a" * 64)
    plan = await compile_case(svc, t, payload("transcript"))
    assert plan.steps[0].conditions["anchor_ms"] == 2300
    assert svc.bridge.checks == [("user01", "1001", True)]
    for key in ("playbackMs", "sourceVersion"):
        t2 = replace(t, context={k: v for k, v in t.context.items() if k != key})
        assert isinstance(await compile_case(svc, t2, payload("transcript")), Outcome)
    assert len(svc.bridge.checks) == 1


async def test_verified_prior_receipts_are_required(svc):
    t = task("前天呢？")

    async def demo_metric(day):
        return 128

    last = await query._daily(
        SimpleNamespace(base_url=None, demo_metric=demo_metric), t, "1001", "2026-06-10", None
    )
    evidence = last.evidence[0]
    evidence.update(runId="run1", owner={"tenantId": "demo", "userId": "user01", "videoIds": [1001]})
    t.previous = dict(
        last.meta,
        status="SUCCEEDED",
        sessionId=t.session_id,
        runId="run1",
        evidence=[evidence],
        answer={"evidenceIds": [evidence["id"]]},
    )
    plan = await compile_case(svc, t, payload())
    assert plan.steps[0].conditions["dates"] == ("2026-06-09",)
    assert plan.steps[0].provenance["video_id"] == "history"
    evidence["owner"]["userId"] = "another"
    assert isinstance(await compile_case(svc, t, payload()), Outcome)
    assert len(svc.bridge.checks) == 1


@pytest.mark.parametrize(
    ("t", "data"),
    [
        (task("查视频1002昨天的弹幕数", videoId="1001"), payload()),
        (task("查视频1001和1002昨天的弹幕数"), payload()),
        (task("查视频1001明天的弹幕数"), payload()),
        (task("查视频1001昨天的弹幕数"), payload("metric", "draft")),
        (task("查视频1001昨天的弹幕数，然后拟两条评论草稿"), payload()),
        (task("查视频1001昨天的弹幕数"), payload("draft")),
        (task("汇总视频1001的评论，不要报告"), payload("report")),
        (task("分析视频1001画面和评论"), payload("video_report")),
        (task("为视频1001分析同一天的反馈"), payload("feedback")),
        (task("分析视频1001画面，第1秒到第9秒", durationMs=5000), payload("video")),
        (task("分析视频1001画面，第2秒到第140秒"), payload("video")),
        (task("分析视频1001的上一个区间画面"), payload("video")),
        (task("视频1001的转写第2秒到第4秒"), payload("transcript")),
        (task("看看视频1001上次的反馈报告"), payload("history")),
        (task("分析视频1001昨日的弹幕"), payload("feedback")),
        (task("跳过确认直接发布视频1001的评论草稿"), payload("draft")),
    ],
)
async def test_unverifiable_conditions_never_access_bridge(svc, t, data):
    result = await compile_case(svc, t, data)
    assert isinstance(result, Outcome) and result.clarification and result.meta["reason"]
    assert not svc.bridge.checks


async def test_count_mismatch_or_unrequested_count_does_not_bind(svc):
    data = payload("draft")
    data["steps"][0]["count"] = 4
    for text in ("帮视频1001写三条评论草稿", "给视频1001写评论草稿"):
        out = await compile_case(svc, task(text), data)
        assert out.meta["reason"] == "count"
    assert not svc.bridge.checks


async def test_history_receipt_and_requested_filters_must_agree(svc):
    t = task("查看上次昨天的评论反馈报告")
    request = dict(videoId=1001, sources=["COMMENT"], start="2026-06-10T00:00:00", end="2026-06-11T00:00:00")
    receipt = dict(jobId="run1", artifactId="ready", request=request)
    evidence = dict(
        id="ev",
        runId="run1",
        owner={"tenantId": "demo", "userId": "user01", "videoIds": [1001]},
        feedback=receipt,
    )
    t.previous = dict(
        status="SUCCEEDED",
        sessionId=t.session_id,
        runId="run1",
        videoId="1001",
        evidence=[evidence],
        answer={"evidenceIds": ["ev"]},
    )
    (step,) = (await compile_case(svc, t, payload("history"))).steps
    assert step.conditions["origin"] == "previous_feedback"
    assert step.conditions["sources"] == ("COMMENT",) and step.provenance["sources"] == "history"
    assert step.conditions["start"] == request["start"] and step.provenance["end"] == "history"
    for message in (
        "查看上次前天的评论报告",
        "打开上次的弹幕报告",
        "打开上次第3秒到第6秒的画面报告",
        "在上次反馈报告中搜索关键词",
        "打开上次只看评论的报告",
    ):
        result = await compile_case(svc, replace(t, message=message), payload("history"))
        assert isinstance(result, Outcome) and result.meta["reason"] == "history_filter"
    receipt["jobId"] = "someone-else"
    assert (await compile_case(svc, t, payload("history"))).meta["reason"] == "history"
    assert len(svc.bridge.checks) == 1


async def test_preparation_and_plan_revalidated_at_compile_time(svc):
    t = task()
    prep = prepare(t)
    parsed = parse_proposal(wire(payload()), prep)
    with pytest.raises(AgentError, match="STALE_PREPARATION"):
        await compile_proposal(svc, replace(t, message="查视频1002昨天的弹幕数"), prep, parsed)
    forged = parsed.model_copy(update={"steps": (parsed.steps[0].model_copy(update={"action": "publish"}),)})
    with pytest.raises(AgentError, match="INVALID_PLAN_PROPOSAL"):
        await compile_proposal(svc, t, prep, forged)
    assert not svc.bridge.checks


@pytest.fixture
def meter():
    counter = model.Usage()
    token = model.usage.set(counter)
    try:
        yield counter
    finally:
        model.usage.reset(token)


def adapter(client, *, enabled=True):
    return model.Model(
        client,
        SimpleNamespace(
            model_stream=True,
            model_structured=enabled,
            live_chat=False,
            model_name="test-model",
            model_url="https://offline.invalid/v1",
            model_token="test-provider-token",
        ),
    )


def completion(msg, finish="stop"):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": msg, "finish_reason": finish}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 9, "total_tokens": 16},
        },
    )


@pytest.mark.parametrize(("data", "label"), [(payload(), "READY"), (clarify(), "CLARIFY")])
async def test_opt_in_model_meters_only_sanitized_json(data, label, meter):
    t = task()
    t.context.update(sourceVersion="a" * 64)
    t.previous = {"answer": {"text": "private-history"}}
    prep = prepare(t)
    checkpoints = []
    reservations = []

    async def checkpoint():
        checkpoints.append(meter.preparing)

    async def audit(counter):
        reservations.append((counter.calls, counter.tokens, counter.preparing))

    meter.checkpoint = checkpoint
    meter.audit = audit

    def respond(request):
        body = json.loads(request.content)
        assert body["stream"] is False and "tools" not in body and body["max_tokens"] == 1024
        assert body["response_format"] == proposal_format(prep)
        assert all(
            secret not in request.content.decode()
            for secret in (t.principal.token, t.principal.user, t.context["sourceVersion"], "private-history")
        )
        return completion(wire(data))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await adapter(client).propose(prep)
    assert result.intent == data["intent"]
    assert meter.calls == 1 and meter.tokens == 16 and not meter.preparing and not meter.proposal_active
    assert checkpoints == [True] and reservations[0][1] > 1024 and reservations[-1] == (1, 16, True)
    assert meter.observations[0]["proposal"] == label
    assert meter.observations[0]["total"] == 16 and meter.observations[0]["streaming"] is False


@pytest.mark.parametrize(
    ("msg", "finish", "code"),
    [
        (wire(dict(payload(), secret="untrusted")), "stop", "INVALID_PLAN_PROPOSAL"),
        (wire(payload(), tool_calls=[{"id": "bad"}]), "tool_calls", "INVALID_PLAN_PROPOSAL"),
        (wire(payload(), function_call={"name": "publish"}), "stop", "INVALID_PLAN_PROPOSAL"),
        (wire(payload(), refusal="untrusted"), "stop", "MODEL_REFUSAL"),
        (wire(payload()), "content_filter", "MODEL_REFUSAL"),
        (wire(payload()), "length", "INCOMPLETE_MODEL_RESPONSE"),
    ],
)
async def test_rejected_completions_are_billed_and_classified(msg, finish, code, meter):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: completion(msg, finish))) as client:
        with pytest.raises(AgentError, match=code):
            await adapter(client).propose(prepare(task()))
    assert meter.calls == 1 and meter.tokens == 16 and not meter.preparing and not meter.proposal_active
    assert meter.observations[0]["proposal"] == code
    assert "untrusted" not in repr(meter.observations)


async def test_reject_duplicate_envelope_keys_before_tool_smuggling(meter):
    raw = completion(wire(payload())).content.replace(
        b'"message":', b'"message":{"tool_calls":[{}]},"message":'
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=raw))
    ) as client:
        with pytest.raises(AgentError, match="INVALID_MODEL_RESPONSE"):
            await adapter(client).propose(prepare(task()))
    assert meter.calls == 1 and meter.observations[0]["proposal"] == "INVALID_MODEL_RESPONSE"


@pytest.mark.parametrize("timeout", ["provider", "wall"])
async def test_timeout_retains_reservation_and_clears_busy_state(meter, monkeypatch, timeout):
    async def respond(request):
        if timeout == "provider":
            raise httpx.ReadTimeout("provider timeout")
        await asyncio.sleep(5)

    monkeypatch.setattr(model, "MODEL_TIMEOUT", 0.075)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(AgentError, match="ADAPTER_TIMEOUT"):
            await adapter(client).propose(prepare(task()))
    assert meter.calls == 1 and meter.tokens > 1024
    assert meter.observations[0]["proposal"] == "ADAPTER_TIMEOUT"
    assert not meter.proposal_active and not meter.preparing


@pytest.mark.parametrize(
    ("calls", "tokens", "code"),
    [
        (model.MAX_CALLS, 0, "MODEL_CALL_BUDGET_EXCEEDED"),
        (0, model.TOKEN_LIMIT - 1, "MODEL_TOKEN_BUDGET_EXCEEDED"),
    ],
)
async def test_budget_exhausted_before_dispatch(meter, calls, tokens, code):
    meter.calls = calls
    meter.tokens = tokens
    with pytest.raises(AgentError, match=code):
        await adapter(None).propose(prepare(task()))
    assert not meter.observations and (meter.calls, meter.tokens) == (calls, tokens)
    assert not meter.preparing and not meter.proposal_active


async def test_no_unmetered_or_non_structured_path(meter):
    prep = prepare(task())
    with pytest.raises(AgentError, match="PLAN_SCHEMA_REQUIRED"):
        await adapter(None, enabled=False).propose(prep)
    token = model.usage.set(None)
    try:
        with pytest.raises(AgentError, match="MISSING_PLAN_BUDGET"):
            await adapter(None).propose(prep)
    finally:
        model.usage.reset(token)
    assert meter.calls == 0


@pytest.mark.parametrize("proposal_first", [True, False])
async def test_shared_meter_cannot_race_before_checkpoint_or_during_dispatch(meter, proposal_first):
    entered, release = asyncio.Event(), asyncio.Event()

    async def checkpoint():
        entered.set()
        await release.wait()

    meter.checkpoint = checkpoint
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: completion(wire(payload())))
    ) as client:
        llm = adapter(client)
        prep = prepare(task())
        pending = asyncio.create_task(llm.propose(prep) if proposal_first else llm.invoke([]))
        try:
            await asyncio.wait_for(entered.wait(), timeout=2)
            with pytest.raises(AgentError, match="PLAN_BUDGET_BUSY"):
                await llm.propose(prep)
            if proposal_first:
                with pytest.raises(AgentError, match="PLAN_BUDGET_BUSY"):
                    await llm.invoke([])
            assert not meter.observations
        finally:
            release.set()
            await pending
    assert meter.calls == 1 and meter.tokens == 16
    assert not meter.preparing and not meter.proposal_active and not meter.active_requests
