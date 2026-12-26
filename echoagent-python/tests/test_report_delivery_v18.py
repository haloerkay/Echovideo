"""Run the local graph, grant checks, frozen snapshot and HTTP transcripts together."""

import json
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from test_feedback_snapshot import BULLET, COMMENT, QUERY
from test_feedback_workflow import client, run
from test_guard_planning_v7 import demo as demo
from test_history import completed
from test_history import svc as svc
from test_native_tools import call, conditions, facts, skill
from test_native_tools import env as env

from echoagent.business import java_length
from echoagent.config import Settings
from echoagent.feedback import workflow as audience
from echoagent.feedback.followup import NUDGE
from echoagent.feedback.quotes import present
from echoagent.feedback.reading import search_feedback
from echoagent.feedback.snapshot import Unit

API = "/api/agent"
MODEL_TEXT = "已向用户展示上次报告中关键词命中的原话与可核实的回复上文。"
REPORT = "给视频1001生成昨天的评论反馈报告"
QUICK = "分析视频1001昨天的评论"


@pytest.mark.parametrize("preference", ["", "，不需要报告"])
async def test_report_preference_survives_missing_target(demo, preference):
    turn, _, _ = demo
    first = await turn("分析昨天的评论" + preference)
    assert first["snapshot"]["status"] == "NEEDS_INPUT"
    answer = (await turn("1001", first))["snapshot"]
    assert answer["status"] == "SUCCEEDED", answer
    assert answer["answer"]["text"].endswith(NUDGE) == (not preference)


async def test_unquoted_report_excerpt_and_dates(svc):
    p = await svc.bridge.principal("demo")
    report = await completed(svc, p, REPORT)
    reply = await completed(
        svc,
        p,
        "把刚才那份报告里提到字幕的原话翻出来，顺便确认什么时候生成的、数据截到哪一天",
        report["snapshot"]["sessionId"],
    )
    answer = reply["snapshot"]
    assert answer["status"] == "SUCCEEDED", answer
    assert "手机上字幕太小" in answer["answer"]["text"]
    assert "数据截止日" in answer["answer"]["text"] and "报告生成时间" in answer["answer"]["text"]


@pytest.mark.parametrize("normalized", [True, False])
async def test_quote_is_user_only_on_snapshot_event_and_chat_history(normalized):
    async with client(Settings(storage_normalized=normalized)) as (http, agent):
        report = await run(http, agent, REPORT)
        sid = report["sessionId"]
        answer = await run(http, agent, "在刚才的报告里搜索“字幕”", sessionId=sid)
        assert answer["status"] == "SUCCEEDED", answer
        rid = answer["runId"]
        result = answer["answer"]
        assert result["userOnlyText"] is True
        quote = "手机上字幕太小"
        assert quote in result["text"] and "数据截止日（北京时间）" in result["text"]
        assert "报告生成时间（北京时间）" in result["text"]
        events = (await http.get(f"{API}/runs/{rid}/events")).text
        assert quote in events and '"userOnlyText":true' in events
        messages = (await http.get(f"{API}/sessions/{sid}/messages")).json()
        assert messages[-1]["text"] == MODEL_TEXT
        evidence = (await http.get(f"{API}/runs/{rid}/evidence/" + result["evidenceIds"][0])).json()
        assert quote not in str(evidence) and evidence["feedback"]["matched_records"] == 1
        assert quote not in (await http.get(f"{API}/traces/" + answer["traceId"])).text
        again = await run(http, agent, "查聊天历史 手机上字幕太小", sessionId=sid)
        assert quote not in str(again["answer"])


async def test_standard_mode_never_receives_quote_body(env):
    submit, _, _, seen = env
    row = await submit(
        REPORT,
        skill("comment-analysis"),
        call("prepare_feedback_materials"),
        lambda b: call("generate_feedback_report", {"materials_id": facts(b)["materials_id"]}),
    )
    assert row["snapshot"]["status"] == "SUCCEEDED"

    before = len(seen)
    out = await submit(
        "在上次报告里搜索“字幕”",
        skill("resource-discovery"),
        lambda b: call("read_report", conditions(b)),
        lambda b: call("search_feedback", dict(result_id=facts(b)["evidence_id"], query="字幕")),
        sessionId=row["snapshot"]["sessionId"],
    )
    assert len(seen) == before + 3 and "手机上字幕太小" not in str(seen[before:])
    assert out["messages"][-1]["text"] == MODEL_TEXT
    assert "手机上字幕太小" in out["snapshot"]["answer"]["text"]
    assert "手机上字幕太小" not in str(out["evidence"])


@pytest.mark.parametrize("inside", [True, False])
def test_parent_must_be_a_snapshot_member(inside):
    parent = Unit.model_validate({**COMMENT, "text": "真实上文"})
    reply = Unit.model_validate(
        {
            **COMMENT,
            "id": "C:8",
            "originalId": "8",
            "reply": True,
            "replyContext": json.dumps([dict(id="7", text="快照外的父评论不应显示")]),
        }
    )
    rows = [reply, Unit.model_validate(BULLET)] + ([parent] if inside else [])
    result = search_feedback(rows, "字幕", include_context=False)
    text, receipt = present(rows, result, "2026-02-15T18:05:01Z", QUERY, demo=False)
    assert ("真实上文" in text) is inside and "快照外" not in text
    assert "这条弹幕没有父评论" in text and ("未在该报告快照中核实" in text) is not inside
    assert "2026-02-16 02:05:01" in text and "截止日（北京时间）：2026-02-15" in text
    assert receipt["matched_records"] == 2 and "字幕" not in str(receipt)


def test_render_budget_moves_cursor_only_past_shown_quotes():
    rows = [
        Unit.model_validate({**COMMENT, "text": "字幕" + "😀" * 900, "id": f"C:{i}", "originalId": str(i)})
        for i in range(1, 11)
    ]
    first = search_feedback(rows, "字幕", include_context=False)
    text, stats = present(rows, first, "2026-02-15T03:04:00Z", QUERY, demo=False)
    assert java_length(text) <= 8000 and "仅显示开头" in text
    offset = stats["next_offset"]
    assert 0 < offset < 10 and not stats["complete"] and text.count("· 评论原话") == offset
    page = search_feedback(rows, "字幕", offset, include_context=False)
    more, _ = present(rows, page, "2026-02-15T03:04:00Z", QUERY, demo=False, offset=offset)
    assert f"C:{offset + 1} ·" in more and f"C:{offset} ·" not in more


@pytest.mark.parametrize("ask", ["帮我生成报告", "好，帮我生成报告", "好的，帮我生成一份完整报告。"])
@pytest.mark.parametrize("first", [QUICK, "视频1001前天的评论高赞前3条", "分析视频1001昨天的弹幕"])
async def test_quick_report_keeps_authorized_snapshot(svc, monkeypatch, first, ask):
    p = await svc.bridge.principal("demo")
    quick = await completed(svc, p, first)
    snap = quick["snapshot"]
    assert snap["status"] == "SUCCEEDED", snap
    assert snap["answer"]["text"].endswith(NUDGE)
    export = AsyncMock(side_effect=AssertionError("no second export"))
    monkeypatch.setattr(audience, "export", export)
    result = await completed(svc, p, ask, snap["sessionId"])
    answer = result["snapshot"]
    assert answer["status"] == "SUCCEEDED", answer
    assert "generate_feedback_report" in result["tools"]
    assert answer["preparationCalls"] == 0 and NUDGE not in answer["answer"]["text"]
    old, new = (item["evidence"][0]["feedback"] for item in (quick, result))
    assert old["request"] == new["request"] and old["dataAsOf"] == new["dataAsOf"]
    assert old["jobId"] != new["jobId"] and "artifactId" not in old and new["artifactId"]
    export.assert_not_awaited()


@pytest.mark.parametrize(
    "text", [REPORT, QUICK + "，不用生成报告", QUICK + "，不用出大网页", "视频1001昨天弹幕数"]
)
async def test_report_nudge_declined_or_irrelevant(svc, text):
    p = await svc.bridge.principal("demo")
    row = await completed(svc, p, text)
    assert row["snapshot"]["status"] == "SUCCEEDED", row["snapshot"]
    assert NUDGE not in row["snapshot"]["answer"]["text"]
    assert bool((await svc.store.get(p.owner, "artifacts", row["snapshot"]["runId"]))["items"]) == (
        text == REPORT
    )


@pytest.mark.parametrize(
    "fault", ["page", "changed_request", "changed_focus", "other_turn", "new_session", "revoked"]
)
async def test_upgrade_rejects_unverified_continuations(svc, monkeypatch, fault):
    p = await svc.bridge.principal("demo")
    row = await completed(svc, p, QUICK)
    sid, rid = (row["snapshot"][key] for key in ("sessionId", "runId"))
    body = dict(message="帮我生成报告", sessionId=sid)
    if fault == "page":
        body["context"] = {"videoId": "1002"}
    elif fault == "other_turn":
        await completed(svc, p, "视频1001昨天的弹幕数", sid)
    elif fault == "new_session":
        body.pop("sessionId")
    elif fault == "revoked":
        monkeypatch.setattr(svc.bridge, "allowed", AsyncMock(return_value=False))
    else:
        job = await svc.store.get(p.owner, "feedback_jobs", rid)
        if fault == "changed_request":
            job["request"]["sources"] = ["DANMAKU"]
        else:
            job["focus"] = "replacement"
        await svc.store.put(p.owner, "feedback_jobs", rid, job)
    submitted = await svc.create(p, body, None)
    current = submitted["runId"]
    await svc.inflight[current]
    result = await svc.store.get(p.owner, "runs", current)
    assert result["snapshot"]["status"] in {"FAILED", "NEEDS_INPUT"}
    assert not result["evidence"] and not result["tools"]
    assert await svc.store.get(p.owner, "feedback_jobs", current) is None


@pytest.mark.parametrize("normalized", [True, False])
async def test_delete_session_unknown_or_wrong_owner(normalized):
    async with client(Settings(storage_normalized=normalized)) as (http, agent):
        row = await run(http, agent, QUICK)
        path = f"{API}/sessions/" + row["sessionId"]
        for url, token in [(path, "other"), (f"{API}/sessions/{uuid4()}", "demo")]:
            result = await http.delete(url, headers={"Authorization": f"Bearer {token}"})
            assert result.status_code == 404 and result.json()["code"] == "SESSION_NOT_FOUND"
        assert (await http.delete(path)).status_code == 202
        assert (await http.delete(path)).status_code == 404
