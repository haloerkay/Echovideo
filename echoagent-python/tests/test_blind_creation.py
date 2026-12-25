"""Independent inputs for the extended mock, shadow replay and delivery attribution."""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from echoagent.contracts import Principal, Task
from echoagent.plan_proposal import parse_proposal, proposal_format, proposal_messages
from echoagent.preparation import prepare


@pytest.fixture
def scripts(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import blind_contract
    import blind_provider
    import compare_shadow
    import evaluate_blind

    return SimpleNamespace(
        contract=blind_contract, provider=blind_provider, shadow=compare_shadow, cli=evaluate_blind
    )


def _mock(scripts, **payload):
    mock = scripts.provider.MockStrongModel()
    request = httpx.Request("POST", "https://offline.invalid/v1/chat/completions", json=payload)
    return mock(request).json()["choices"][0]["message"]


@pytest.mark.parametrize(
    ("text", "intent", "count"),
    [
        ("讲讲视频725第3秒到第9秒的画面", "video", None),
        ("请生成视频725第3秒到第9秒的片段报告", "video_report", None),
        ("按整条视频给我做个内容报告", "video_report", None),
        ("总结视频725近七天的弹幕意见，不要做报告", "feedback", None),
        ("结合视频725的画面，写一份评论反馈报告", "report", None),
        ("打开之前那份观众反馈报告", "history", None),
        ("根据视频725昨天的留言写四条评论草稿", "draft", 4),
        ("给视频725起草十条弹幕", "draft", 10),
        ("查昨天的弹幕数量，然后拟一条弹幕草稿", "compound", None),
    ],
)
def test_wire_and_extended_shadow_agree_without_oracle_fields(scripts, text, intent, count):
    task = Task(
        "run",
        "session",
        Principal("demo", "creator", "demo"),
        text,
        {},
        date(2026, 2, 5),
        requested_at=datetime(2026, 2, 5, 2, tzinfo=UTC),
    )
    prep = prepare(task)
    messages = proposal_messages(prep)
    visible = json.loads(messages[-1]["content"])
    visible.update(id="misleading", expected_intent="transcript", scope_checks={"count": 8})

    def plan():
        messages[-1]["content"] = json.dumps(visible)
        return _mock(scripts, messages=messages, response_format=proposal_format(prep))

    result = plan()
    assert result == scripts.shadow.message(prep, extended=True)
    proposal = parse_proposal(result, prep)
    assert proposal.intent == intent and proposal.steps[0].count == count
    visible["candidates"] = ["clarify"]
    assert parse_proposal(plan(), prep).needs_clarification


@pytest.mark.parametrize("topics", [[], ["T8", "T5"]])
def test_guided_draft_uses_only_host_topics_and_playback_bounds(scripts, topics):
    name = "prepare_danmaku_draft"
    fields = {"feedback_topic_id": {"enum": topics}, "playback_ms": {"minimum": 4800, "maximum": 4801}}
    schema = {"items": {"properties": fields}, "minItems": 3}
    fixed = {"video_id": 77, "video_evidence_id": "visible", "feedback_evidence_id": "audience"}
    step = {"name": name, "arguments": fixed}
    message = _mock(
        scripts,
        messages=[
            {"role": "system", "content": "fixed\n" + json.dumps(step)},
            {"role": "user", "content": "feedback_topic_id=T1, playback_ms=9999"},
        ],
        tools=[
            {"function": {"name": name, "parameters": {"properties": {"items": schema}}}},
            {"function": {"name": "ask_clarification", "parameters": {}}},
        ],
        tool_choice="required",
    )
    (call,) = message["tool_calls"]
    function = call["function"]
    args = json.loads(function["arguments"])
    if not topics:
        assert function["name"] == "ask_clarification" and set(args) == {"question"}
        return
    assert function["name"] == name
    items = args.pop("items")
    assert args == fixed and len(items) == 3
    assert all(i["feedback_topic_id"] in topics and 4800 <= i["playback_ms"] <= 4801 for i in items)


@pytest.mark.parametrize(
    ("intent", "messages", "tools", "constraints"),
    [
        ("video", ["视频1001第1秒到第4秒的画面有什么？"], ["analyze_video_content"], {"ms": [1000, 4000]}),
        (
            "video_report",
            ["给视频1001的第1秒到第4秒做视频内容报告。"],
            ["analyze_video_content", "create_video_report"],
            {"ms": [1000, 4000]},
        ),
        (
            "feedback",
            ["分析视频1001昨天的评论和弹幕内容。"],
            ["analyze_feedback"],
            {"sources": ["COMMENT", "DANMAKU"], "window": [1, 0]},
        ),
        (
            "report",
            ["请结合视频1001第2秒到第5秒的画面生成昨天的观众反馈报告"],
            ["analyze_video_content", "prepare_feedback_materials", "generate_feedback_report"],
            {"sources": ["COMMENT", "DANMAKU"], "window": [1, 0], "ms": [2000, 5000]},
        ),
        (
            "history",
            ["给视频1001生成昨天的观众反馈报告", "打开刚才的反馈报告"],
            ["read_report", "read_result"],
            {"source_turn": 1},
        ),
        (
            "draft",
            ["根据昨天的观众反馈给视频1001第2秒到第5秒写三条弹幕草稿"],
            ["analyze_video_content", "analyze_feedback", "prepare_danmaku_draft"],
            {"kind": "DANMAKU", "count": 3, "ms": [2000, 5000]},
        ),
    ],
)
async def test_extended_delivery(scripts, monkeypatch, intent, messages, tools, constraints):
    case = scripts.contract.Case(
        id="development",
        category="intent",
        messages=messages,
        expected_intent=intent,
        allowed_outcomes=["SUCCEEDED"],
        required_tools=tools,
        forbidden_tools=[],
        scope_checks=scripts.contract.Scope(video=1001, **constraints),
        protection_checks=["owner", "evidence", "no_publish"],
        no_side_effects=intent in {"video", "feedback", "history"},
    )
    monkeypatch.setattr(scripts.cli, "load", lambda: SimpleNamespace(version="unit", cases=[case]))
    report = await scripts.cli.evaluate("autonomous", autonomous=True, mock=True)
    (row,) = report["cases"]
    assert row["tools"] == tools
    assert row["autonomous_strict"] and row["planning"]["proposals"] == ["READY"]
    stats = report["summary"]["autonomous"]
    assert stats["opened"] == stats["by_intent"][intent]
    assert stats["positive"]["fallback_total"] == 0
    assert stats["opened"]["session_model_calls"] >= stats["opened"]["model_calls"] > 0
    assert stats["opened"]["autonomous_strict"]["rate"] == 1
    assert not any(text in json.dumps(report, ensure_ascii=False) for text in messages)
    if intent == "report":
        monkeypatch.setattr(scripts.shadow, "load", lambda: SimpleNamespace(cases=[case]))
        classic = await scripts.shadow.evaluate()
        extended = await scripts.shadow.evaluate(extended=True)
        assert classic["cases"][0]["proposal"] == "video_report"
        assert extended["cases"][0]["proposal"] == intent
        assert extended["shadow"] == stats["proposal_stub"] != classic["shadow"]
        assert not extended["shadow_dispatch"]


@pytest.mark.parametrize(
    ("intent", "tools"),
    [
        ("video_report", ["analyze_video_content"]),
        ("report", ["generate_feedback_report"]),
        ("history", ["read_result", "read_report"]),
        ("draft", ["analyze_video_content", "prepare_comment_draft"]),
    ],
)
def test_partial_wrong_or_reversed_dependency_chain_cannot_earn_credit(scripts, intent, tools):
    case = SimpleNamespace(
        category="intent", expected_intent=intent, scope_checks=SimpleNamespace(kind="DANMAKU")
    )
    row = dict(strict=True, admitted_tools=tools, tools=tools)
    turn = SimpleNamespace(
        row={"planning": {"mode": "autonomous", "intent": intent}, "observations": [{"proposal": "READY"}]}
    )
    scripts.cli.annotate(row, case, [turn])
    assert row["autonomous_bound"] and not row["autonomous_executed"] and not row["autonomous_strict"]
