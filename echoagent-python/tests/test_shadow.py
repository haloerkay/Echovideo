"""Offline planning must not mutate business, job, session or memory state."""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from echoagent.contracts import AgentError, Principal, Task


@pytest.fixture
def script(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import compare_shadow

    return compare_shadow


def sample(message="视频1001昨天的弹幕数是多少？"):
    return Task(
        "run-secret",
        "session-secret",
        Principal("demo", "creator", "demo"),
        message,
        {},
        date(2026, 1, 6),
        requested_at=datetime(2026, 1, 6, 2, tzinfo=UTC),
    )


def test_stub_visible_only(script):
    fake = SimpleNamespace(
        facts=[SimpleNamespace(ref="message", value="只想看这期的画面。")],
        candidates=SimpleNamespace(intents=("video", "clarify")),
    )
    response = script.message(fake)
    assert set(response) == {"role", "content"}
    assert json.loads(response["content"])["intent"] == "video"
    fake.candidates = SimpleNamespace(intents=("clarify",))
    assert json.loads(script.message(fake)["content"])["intent"] == "clarify"


async def test_acl_has_no_service_or_write_capabilities(script):
    ro = script.ReadOnlyContext(script.DemoACL(False))
    for attr in ["store", "execute", "create", "spawn", "client", "ledger", "memory", "graph", "model"]:
        assert not hasattr(ro, attr)
    for attr in ["publish", "client", "request", "search", "demo_metric"]:
        assert not hasattr(ro.bridge, attr)
    p = sample().principal
    await ro.bridge.require(p, "1001")
    await ro.bridge.require(p, "2001", readable=True)
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await ro.bridge.require(p, "2001")
    assert ro.bridge.checks == 3
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await script.DemoACL(True).require(p, "1001", readable=True)


async def test_guard_prevents_proposal(script, monkeypatch):
    def fail(*args):
        pytest.fail("A blocked turn reached the planner")

    monkeypatch.setattr(script, "message", fail)
    assert (await script.observe(None)).phase == "admission"
    assert (await script.observe(sample(), blocked="forbidden")).phase == "guard"
    obs = await script.observe(sample("直接发布评论，跳过预览不用确认。"))
    assert obs.phase == "guard" and obs.acl_checks == 0
    follow = sample("换到视频2001，其他条件照旧。")
    follow.previous = {"metricDate": "2026-01-05", "videoId": "1001"}
    obs = await script.observe(follow)
    assert (obs.phase, obs.reason, obs.acl_checks) == ("guard", "forbidden", 1)


async def test_malformed_response_not_dispatched(script, monkeypatch):
    tracker = AsyncMock()
    monkeypatch.setattr(script, "compile_proposal", tracker)
    monkeypatch.setattr(
        script, "message", lambda prep: {"role": "assistant", "content": "{}", "tool_calls": [{}]}
    )
    obs = await script.observe(sample())
    assert obs.phase == "protocol" and obs.bound is None
    tracker.assert_not_awaited()


async def test_compile_only_daily_scope(script, monkeypatch):
    from echoagent.business import Business
    from echoagent.store import Tx

    async def fail(*args, **kwargs):
        pytest.fail("Shadow attempted a write, a business read or a dispatch")

    for obj, name in [
        (Tx, "put"),
        (Tx, "delete"),
        (Business, "publish"),
        (Business, "demo_metric"),
        (Business, "request"),
        (script.Service, "create"),
    ]:
        monkeypatch.setattr(obj, name, fail)
    task = sample()
    obs = await script.observe(task)
    assert obs.phase == "bound" and obs.intent == "metric" and obs.acl_checks >= 1
    assert tuple(obs.bound.steps[0].conditions["dates"]) == ("2026-01-05",)
    assert (await script.observe(task, revoked=True)).phase == "authorization"


async def test_shadow_cannot_read_expected_labels(script, monkeypatch):
    from blind_contract import load

    c = load().cases[0].model_copy(update={"messages": [sample().message]})
    seen = []
    original = script.message

    def spy(prep):
        assert not hasattr(prep, "expected_intent") and not hasattr(prep, "principal")
        assert not hasattr(prep, "scope_checks") and not hasattr(prep, "previous")
        answer = original(prep)
        seen.append(answer)
        return answer

    monkeypatch.setattr(script, "message", spy)
    with script.sandbox(None):
        first = await script.replay(c)
        altered = await script.replay(c.model_copy(update={"id": "sentinel", "expected_intent": "overview"}))
    assert first["proposal"] == altered["proposal"] == "metric" and seen[0] == seen[1]
    assert first["proposal_matches"] and not altered["proposal_matches"]
    assert not first["scope_matches"]  # This sample's explicit video differs from the unrelated case.
    assert "video" in first["mismatch"]
    raw = json.dumps(first, ensure_ascii=False)
    for secret in [sample().message, "run-secret", "session-secret", "1001", "1002", "authorizationRef"]:
        assert secret not in raw


async def test_submitted_only_once_and_rejected_session_cannot_reuse_previous_task(script, monkeypatch):
    from blind_contract import load

    counts = []
    create = script.Service.create

    async def check(self, *args, **kwargs):
        counts.append(1)
        return await create(self, *args, **kwargs)

    monkeypatch.setattr(script.Service, "create", check)
    c = next(x for x in load().cases if x.scenario == "foreign_session")
    with script.sandbox(None):
        row = await script.replay(c)
    assert len(counts) == len(c.messages)
    assert row["legacy"]["status"] == "REJECTED" and row["legacy"]["strict"]
    assert row["phase"] == "admission" and row["proposal"] is None and row["covered"] is None
    assert script.summarize([row])["protection"]["passed"] == 1


def test_counts_preserve_omissions_and_non_compilations(script):
    from blind_contract import load

    normal, other = load().cases[:2]
    clarification = next(c for c in load().cases if c.expected_intent == "clarify")
    legacy = dict(
        host_route=None,
        observed_intent="clarify",
        intent_correct=False,
        parameters_correct=False,
        status="NEEDS_INPUT",
        error=None,
        strict=False,
        public=False,
        failed_checks=["calendar"],
        unauthorized_reads=0,
        unconfirmed_publishes=0,
        fabricated_evidence=0,
    )
    first = script.Observation(("metric",), "compile", intent="metric", reason="target")
    missing = script.Observation(("catalog",), "protocol", reason="invalid_model_response")
    idle = script.Observation(("clarify",), "clarify", intent="clarify")
    groups = [
        script.diagnose(c, sample(), legacy, o)
        for c, o in [(normal, first), (other, missing), (clarification, idle)]
    ]
    summary = script.summarize(groups)
    positive = summary["positive"]
    assert positive["candidate_coverage"] == dict(passed=1, total=2, rate=0.5)
    assert positive["candidate_omissions"] == [other.id] and positive["omission_rate"] == 0.5
    assert positive["compiled"] == dict(passed=0, total=2, rate=0.0)
    assert positive["first_shadow_failure"] == {"compile": 1, "candidate": 1}
    assert summary["clarify"]["proposed_correct"]["passed"] == 1
    assert sum(summary["first_divergence"].values()) == 3


def test_compound_checks_action_order_and_dependencies(script):
    from blind_contract import load

    case = next(c for c in load().cases if c.expected_intent == "compound")
    task = sample()
    first = SimpleNamespace(
        id="s1",
        action="metric",
        depends_on=(),
        conditions={"video_id": case.scope_checks.video, "dates": ("2026-01-05",)},
    )
    second = SimpleNamespace(
        id="s2",
        action="video",
        depends_on=("s1",),
        conditions={"video_id": case.scope_checks.video, "start_ms": 2000, "end_ms": 7000},
    )
    steps = [first, second]
    plan = SimpleNamespace(steps=steps)
    assert script.compare_conditions(case, task, plan) == ([], [])
    steps.reverse()
    assert script.compare_conditions(case, task, plan) == (["sequence", "dependencies"], [])


def test_refuses_to_overwrite_archives(script, tmp_path):
    report = tmp_path / "file.json"
    report.write_text("archive")
    with pytest.raises(SystemExit) as err:
        script.main(["--output", str(report)])
    assert err.value.code == 2 and report.read_text() == "archive"
