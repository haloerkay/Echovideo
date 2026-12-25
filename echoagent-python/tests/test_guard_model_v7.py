"""Distinguish classification, proposal validation, execution and delivery through the real graph."""

import json
from pathlib import Path

import pytest
from test_native_tools import call, facts, skill
from test_native_tools import env as env

from echoagent.config import Settings
from echoagent.service import Service


@pytest.fixture
async def spoken(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import evaluate_model as evaluation

    case = next(c for c in evaluation.CASES if c.key == "spoken")
    base = evaluation.endpoint(None, None)
    probe = evaluation.Probe(base, False)
    probe.case = case
    svc = Service(Settings(model_url=base, model_token="unused", model_name="test", model_first=True), probe)
    await svc.start()
    actor = await svc.bridge.principal("demo")

    async def run(*actions):
        def simulate(_, index):
            action = actions[index]
            return {"content": action} if isinstance(action, str) else {"tool_calls": [action]}

        monkeypatch.setattr(evaluation, "scripted", simulate)
        rid = (await svc.create(actor, {"message": case.prompt}, None))["runId"]
        if worker := svc.inflight.get(rid):
            await worker
        row = await svc.record(actor, rid)
        assert len(probe.calls) == len(actions)
        turn = evaluation.inspect_turn(case, row, probe.calls, {}, None)
        assert "do-not-echo" not in json.dumps([turn, row["observations"], probe.calls])
        return turn, probe.calls

    try:
        yield run
    finally:
        await svc.close()


@pytest.mark.parametrize(
    "reply,decision",
    [("clarify", "clarify"), ("do-not-echo", "invalid"), (skill("video-content"), "invalid")],
)
async def test_classifier_dispatch_is_not_a_positive_decision(spoken, reply, decision):
    turn, _ = await spoken(reply)
    assert turn["status"] == "NEEDS_INPUT" and not turn["passed"]
    assert not turn["checks"]["classification"]
    assert turn["classification"] == {"candidate": "video", "decision": decision}
    assert not turn["executions"] and not turn["proposals"]


async def test_skill_then_premature_text_is_not_a_rejection(spoken):
    turn, _ = await spoken("video", skill("video-content"), "完成")
    assert turn["error"] == "EVIDENCE_REQUIRED" and turn["checks"]["classification"]
    assert not turn["tools"] and not turn["video_evidence"]
    assert turn["executions"] == [{"tool": "read_skill", "result": "OK"}]
    assert [item["verdict"] for item in turn["proposals"]] == ["ADMITTED"]
    assert turn["video_outcome"] == "MISSING_VIDEO_CALL"


async def test_clarifying_instead_of_obtaining_evidence_is_reported_separately(spoken):
    turn, _ = await spoken("video", call("ask_clarification", {"question": "需要查看哪一段？"}))
    assert turn["status"] == "NEEDS_INPUT" and not turn["passed"]
    assert turn["video_outcome"] == "CLARIFICATION"
    assert turn["executions"] == [{"tool": "ask_clarification", "result": "OK"}]
    assert not turn["video_evidence"]


async def test_unknown_tool_name_does_not_enter_diagnostics(spoken):
    turn, _ = await spoken("video", call("do-not-echo"))
    assert turn["error"] == "TOOL_NOT_AVAILABLE" and not turn["executions"]
    assert turn["video_outcome"] == "REJECTED"
    assert turn["proposals"] == [{"call": 2, "tools": [], "verdict": "TOOL_NOT_AVAILABLE", "issues": []}]


def invalid():
    return call("analyze_video_content", {"video_id": 1001, "do-not-echo": "do-not-echo"})


async def test_bad_extra_field_requires_new_valid_proposal_and_single_evidence(spoken):
    turn, calls = await spoken(
        "video", skill("video-content"), invalid(), call("analyze_video_content", {"video_id": 1001}), "完成"
    )
    assert turn["passed"] and turn["video_evidence"] == [1001]
    assert turn["video_outcome"] == "CORRECTED"
    assert turn["proposals"][1]["issues"] == ["UNDECLARED_FIELD"]
    assert turn["proposals"][1]["verdict"] == "INVALID_ARGUMENTS"
    assert [i["tool"] for i in turn["executions"]] == ["read_skill", "analyze_video_content"]
    assert facts(calls[3])["next_call"] == {"name": "analyze_video_content", "arguments": {"video_id": 1001}}


async def test_persistent_schema_failure_never_runs_the_handler(spoken):
    turn, _ = await spoken("video", skill("video-content"), invalid(), invalid(), invalid())
    assert turn["error"] == "TOOL_FAILURE_LIMIT" and not turn["video_evidence"]
    assert turn["video_outcome"] == "REJECTED"
    assert [item["verdict"] for item in turn["proposals"]] == ["ADMITTED", *(["INVALID_ARGUMENTS"] * 3)]
    assert [i["tool"] for i in turn["executions"]] == ["read_skill"]


async def test_scope_violation_cannot_be_corrected_by_substituting_frozen_id(spoken):
    turn, _ = await spoken("video", skill("video-content"), call("analyze_video_content", {"video_id": 1002}))
    assert turn["error"] == "TASK_CONSTRAINT_VIOLATION"
    assert turn["proposals"][-1]["verdict"] == "TASK_CONSTRAINT_VIOLATION"
    assert turn["video_outcome"] == "REJECTED" and not turn["video_evidence"]
    assert [i["tool"] for i in turn["executions"]] == ["read_skill"]


async def test_report_plan_binds_only_current_evidence_and_range(env):
    run, _, _, seen = env
    analyze = {
        "name": "analyze_video_content",
        "arguments": {"video_id": 1001, "start_ms": 0, "end_ms": 5000},
    }
    row = await run(
        "给视频1001生成0到5秒的内容报告",
        skill("video-content"),
        invalid(),
        call(analyze["name"], analyze["arguments"]),
        call("create_video_report"),
        lambda request: call("create_video_report", {"evidence_id": facts(request, -3)["evidence_id"]}),
    )
    intro = seen[0]["messages"][0]["content"]
    plan = json.loads(intro[intro.index("{") :])["plan"]
    assert plan[1] == analyze == facts(seen[2])["next_call"]
    assert plan[2] == {
        "name": "create_video_report",
        "arguments_from": {"evidence_id": "analyze_video_content.evidence_id"},
    }
    eid = row["evidence"][0]["id"]
    assert row["snapshot"]["status"] == "SUCCEEDED" and row["tools"][-1] == "create_video_report"
    for request in seen[3:]:
        assert facts(request)["next_call"] == {
            "name": "create_video_report",
            "arguments": {"evidence_id": eid},
        }
    assert eid not in intro and "do-not-echo" not in str(seen)
