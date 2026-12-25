"""Guided steps are advisory until a real tool call passes both guards."""

import json
from dataclasses import replace

import pytest
from test_native_tools import call, skill
from test_native_tools import env as env

from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.trace_metrics import model_attributes
from echoagent.video.bridge import video


@pytest.fixture
async def guided(env):
    run, svc, p, seen = env
    svc.settings = svc.ledger.settings = replace(svc.settings, model_guided=True)
    return run, svc, p, seen


def step(body):
    assert body["tool_choice"] == "required"
    choices = {f["function"]["name"]: f["function"] for f in body["tools"]}
    choices.pop("ask_clarification")
    assert len(choices) == 1
    name, tool = choices.popitem()
    params = tool["parameters"]
    assert params["additionalProperties"] is False
    values = {key: prop["enum"][0] for key, prop in params["properties"].items() if "enum" in prop}
    assert not set(values) - set(params["required"])
    return name, values


def propose(body):
    return call(*step(body))


async def test_host_initial_skill_and_final_answer_need_no_provider_echo(guided):
    run, _, _, seen = guided
    row = await run("查视频1001昨天的弹幕数", propose)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert len(seen) == row["snapshot"]["totalModelCalls"] == 1
    assert row["tools"] == ["read_skill", "query_video_metrics"]
    assert row["meta"]["hostSkill"] == "video-metrics"
    assert row["snapshot"]["executionPolicy"]["foreground"]["guidedTools"] is True
    assert "128" in row["snapshot"]["answer"]["text"]
    name, args = step(seen[0])
    assert name == "query_video_metrics" and args["video_id"] == 1001
    assert args["date"] == row["evidence"][0]["data"]["date"]


async def test_comparison_uses_remaining_dates_in_order(guided):
    run, _, _, seen = guided
    row = await run("对比视频1001昨天和前天的弹幕数", propose, propose, propose)
    assert "hostSkill" not in row["meta"]
    assert row["tools"] == ["read_skill", "query_video_metrics", "query_video_metrics"]
    dates = [step(body)[1]["date"] for body in seen[1:]]
    assert dates[0] != dates[1] and dates == [e["data"]["date"] for e in row["evidence"]]


def artifact_ready(row):
    [event] = [event for event in row["events"] if event["type"] == "ARTIFACT_READY"]
    return event["data"]["url"] in row["snapshot"]["answer"]["text"]


async def test_report_step_requires_live_evidence_and_no_forged_completion(guided):
    run, _, _, seen = guided
    row = await run("给视频1001生成0到5秒的内容报告", propose, propose, "我已生成伪造报告", propose)
    assert row["tools"] == ["read_skill", "analyze_video_content", "create_video_report"]
    assert "伪造报告" not in str(seen[-1]) and "伪造报告" not in str(row)
    assert step(seen[1]) == ("analyze_video_content", {"video_id": 1001, "start_ms": 0, "end_ms": 5000})
    assert step(seen[-1]) == ("create_video_report", {"evidence_id": row["evidence"][0]["id"]})
    assert row["snapshot"]["totalModelCalls"] == 4 and artifact_ready(row)
    assert row["meta"]["missingCallRetries"] == 1


async def test_early_answer_is_not_a_tool_or_a_clarification(guided):
    run, _, _, seen = guided
    row = await run("视频1001的画面是怎样的", propose, "没取证的第一次", "没取证的第二次")
    assert row["snapshot"]["errorCode"] == "EVIDENCE_REQUIRED"
    assert row["snapshot"]["totalModelCalls"] == 3 and not row["evidence"]
    assert not any("没取证" in str(v) for v in (seen, row))
    assert [s["tool"] for s in row["toolSpans"]] == ["read_skill"]


async def test_invalid_proposal_requires_new_call_and_wrong_target_fails(guided):
    run, _, _, seen = guided
    invalid = call("analyze_video_content", {"video_id": 1001, "unknown": "sensitive-placeholder"})
    row = await run("分析视频1001的画面", propose, invalid, propose)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert row["tools"] == ["read_skill", "analyze_video_content"]
    assert "sensitive-placeholder" not in json.dumps([seen[-1], row])
    other = await run("分析视频1001的画面", propose, call("analyze_video_content", {"video_id": 1002}))
    assert other["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION"
    assert not other["evidence"]


@pytest.mark.parametrize(
    "payload",
    [
        call("analyze_video_content", {"video_id": 1001, "focus": "ignored condition"}),
        call("read_result", {"result_id": "foreign"}),
        skill("video-content"),
    ],
)
async def test_hidden_tools_or_fields_never_reach_handler(guided, payload):
    run, _, _, _ = guided
    row = await run("分析视频1001的画面", propose, payload)
    assert row["snapshot"]["errorCode"] in {"NO_PROGRESS", "TASK_CONSTRAINT_VIOLATION", "TOOL_NOT_AVAILABLE"}
    assert [s["tool"] for s in row["toolSpans"]] == ["read_skill"]


async def test_plain_chat_is_not_forced_and_can_clarify(guided):
    run, _, _, seen = guided
    row = await run("什么是长镜头", "连续拍摄的镜头。")
    assert row["meta"]["plainChat"] and "tool_choice" not in seen[-1]
    question = await run("分析视频1001的画面", call("ask_clarification", {"question": "需要分析哪一段？"}))
    assert question["snapshot"]["status"] == "NEEDS_INPUT" and not question["evidence"]


async def test_draft_preview_bound_to_receipt_never_auto_posts(guided, monkeypatch):
    run, svc, p, seen = guided

    async def never(*args, **kwargs):
        pytest.fail("no publishing in the native loop")

    monkeypatch.setattr(svc.bridge, "publish", never)

    def draft(body):
        name, args = step(body)
        assert name == "prepare_comment_draft" and args["video_id"] == 1001
        return call(name, {**args, "items": [{"text": "哪一段最想展开？"}]})

    row = await run("给视频1001写一条评论草稿", propose, propose, draft)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert step(seen[-1])[1]["video_evidence_id"] == row["evidence"][0]["id"]
    assert (await svc.store.get(p.owner, "creator_drafts", row["snapshot"]["runId"]))["state"] == "DRAFT"


async def test_feedback_report_material_reference_is_not_an_answer(guided):
    run, _, _, seen = guided
    row = await run("给视频1001生成昨天的观众反馈报告", propose, propose)
    assert row["snapshot"]["status"] == "SUCCEEDED" and artifact_ready(row)
    guided_steps = [step(b) for b in seen if "tools" in b]
    assert guided_steps[0] == ("prepare_feedback_materials", {})
    assert guided_steps[1][0] == "generate_feedback_report"
    assert guided_steps[1][1]["materials_id"].startswith("fb_")
    assert row["meta"]["hostSkill"] == "audience-report"


async def test_guidance_policy_frozen_on_restore(guided):
    run, svc, _, _ = guided
    row = await run("查视频1001昨天的弹幕数", propose)
    svc.restore(row)
    svc.settings = replace(svc.settings, model_guided=False)
    with pytest.raises(AgentError, match="EXECUTION_POLICY_CHANGED"):
        svc.restore(row)


def test_guidance_requires_model_first(monkeypatch):
    monkeypatch.setenv("ECHO_MODEL_GUIDED", "1")
    monkeypatch.delenv("ECHO_MODEL_FIRST", raising=False)
    with pytest.raises(ValueError, match="ECHO_MODEL_FIRST"):
        Settings.env()


async def test_retries_share_a_budget_and_trace_separates_actual_execution(guided):
    run, _, _, _ = guided
    malformed = call("query_video_metrics", {"video_id": "bad-value"})
    row = await run("查视频1001昨天的弹幕数", "已经完成", malformed, malformed)
    assert row["snapshot"]["errorCode"] == "TOOL_FAILURE_LIMIT"
    obs = [model_attributes(o)[0] for o in row["observations"]]
    assert [o["model.expected_tool"] for o in obs] == ["query_video_metrics"] * 3
    assert [o["model.validation"] for o in obs] == [
        "MISSING_TOOL_CALL",
        "INVALID_ARGUMENTS",
        "INVALID_ARGUMENTS",
    ]
    assert "bad-value" not in str(obs) and "已经完成" not in str(obs)
    assert obs[-1]["model.issues"]
    assert [s["tool"] for s in row["toolSpans"]] == ["read_skill"]


async def test_overview_and_history_use_admitted_read_scopes(guided):
    run, _, _, seen = guided
    row = await run("视频1001弹幕数", propose, propose)
    assert row["evidence"][0]["analysis"]["totalMessages"] == 120
    assert step(seen[-1])[0] == "query_danmaku"
    reply = await run("查看聊天记录", propose, propose, sessionId=row["snapshot"]["sessionId"])
    assert "120" in reply["snapshot"]["answer"]["text"]
    assert "120 条" not in str(seen[-1])


async def test_transcript_and_public_view_do_not_authorize_creator_statistics(guided):
    run, svc, p, _ = guided
    version = (await video(svc).identity(p, "1001"))["asset"]["sourceVersion"]
    row = await run(
        "读刚才的转写",
        propose,
        propose,
        context={"videoId": "1001", "sourceVersion": version, "playbackMs": 45000},
    )
    assert row["evidence"][0]["transcript"]["fragments"]
    row = await run("分析视频2001第3秒到第6秒的画面。", propose, propose)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    denied = await run("查视频2001昨天的弹幕数。")
    assert denied["snapshot"]["errorCode"] == "FORBIDDEN"
    assert denied["snapshot"]["totalModelCalls"] == 0
    assert not denied.get("observations") and not denied.get("toolSpans")


async def test_timeout_charged_to_waiting_job_and_never_replayed(guided):
    import httpx

    run, svc, p, seen = guided

    def timeout(body):
        assert step(body)[0] == "prepare_feedback_materials"
        raise httpx.ReadTimeout("transient")

    row = await run("给视频1001生成观众反馈报告", timeout)
    snap = row["snapshot"]
    job = await svc.store.get(p.owner, "feedback_jobs", snap["runId"])
    assert snap["errorCode"] == "ADAPTER_TIMEOUT"
    assert len(seen) == snap["totalModelCalls"] == 1
    assert job["phase"] == "FAILED" and job["pending_plan"]
    assert job["planning_usage"][0] == 1
    assert job["planning_usage"][1] > 0
    assert row["observations"][0]["expected_tool"] == "prepare_feedback_materials"
    assert not row["evidence"]


@pytest.mark.parametrize("term", ["啊" * 81, "🍎" * 41])
async def test_unrepresentable_history_term_does_not_start_model(guided, term):
    run, _, _, seen = guided
    row = await run("查看聊天记录 " + term)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not seen


async def test_range_outside_tool_contract_never_advertised(guided):
    run, _, _, seen = guided
    row = await run("分析视频1001第3601秒到第3605秒的画面")
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not seen


async def test_history_report_resolves_current_session_then_exact_requested_page(guided):
    run, _, _, seen = guided
    report = await run("给视频1001生成观众反馈报告", propose, propose)
    sid = report["snapshot"]["sessionId"]
    for query, tool, request in [
        ("在上次报告里搜索“字幕”", "search_feedback", {"query": "字幕"}),
        ("查看上次报告的第一个主题", "read_result", {"section": "topics", "limit": 1, "offset": 0}),
    ]:
        row = await run(query, propose, propose, sessionId=sid)
        assert row["snapshot"]["status"] == "SUCCEEDED"
        assert row["meta"]["hostSkill"] == "resource-discovery"
        assert row["meta"]["feedbackRunId"] == report["snapshot"]["runId"]
        assert row["tools"] == ["read_skill", "read_report", tool]
        assert step(seen[-2])[1]["run_id"] == report["snapshot"]["runId"]
        assert step(seen[-1]) == (tool, {"result_id": row["evidence"][0]["id"], **request})
        assert "字幕" in row["snapshot"]["answer"]["text"]
    invalid = await run(
        "在上次报告里搜索“字幕”",
        propose,
        call("search_feedback", {"result_id": "foreign", "query": "画面"}),
        sessionId=sid,
    )
    assert invalid["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION"
    assert [s["tool"] for s in invalid["toolSpans"]] == ["read_skill", "read_report"]
