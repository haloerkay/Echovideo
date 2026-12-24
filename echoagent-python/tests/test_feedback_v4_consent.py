"""The creator must consent before degrading a grounded report to feedback-only evidence."""

import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

import httpx
import pytest

from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service

REPORT = "给视频1001做一份观众反馈报告"
CONSENT = "只看评论和弹幕"


@asynccontextmanager
async def session(transport=None, **options):
    svc = Service(Settings(feedback_require_visual=True, **options), transport)
    await svc.start()
    try:
        yield svc, await svc.bridge.principal("demo-alice")
    finally:
        await svc.close()


async def submit(svc, p, msg=REPORT, *, old=None, key=None, **body):
    if old:
        body.update(sessionId=old["sessionId"], replyToRunId=old["runId"])
    row = await svc.create(p, dict(message=msg, **body), key)
    rid = row["runId"]
    if task := svc.inflight.get(rid):
        await task
    return await svc.owned(p, rid)


def window():
    end = datetime.now(SHANGHAI).replace(microsecond=0) - timedelta(minutes=1)
    start = end - timedelta(days=3, hours=2, seconds=13)
    return start.replace(tzinfo=None), end.replace(tzinfo=None)


async def test_vue_report_reuses_exact_scope_and_snapshot_after_restart(tmp_path, monkeypatch):
    from echoagent.feedback import workflow

    original = workflow.export
    calls = []

    async def count(*args):
        calls.append(args[-1])
        return await original(*args)

    monkeypatch.setattr(workflow, "export", count)
    cfg = dict(database=f"sqlite+aiosqlite:///{tmp_path}/feedback.db")
    start, end = window()
    msg = f"请分析视频1001从{start}到{end}的弹幕和评论，生成一份观众反馈报告。重点关注：字幕"
    async with session(**cfg) as (svc, p):
        first = await submit(svc, p, msg)
        assert first["status"] == "NEEDS_INPUT" and CONSENT in first["clarification"]
        assert len(calls) == 1
        assert not await svc.store.get(p.owner, "artifacts", first["runId"])
    async with session(**cfg) as (svc, p):
        invalid = await submit(svc, p, "好的。改到视频1002", old=first)
        assert invalid["status"] == "NEEDS_INPUT" and len(calls) == 1
        second = await submit(svc, p, CONSENT, old=invalid, key="confirm")
        assert second["status"] == "SUCCEEDED"
        assert second == await submit(svc, p, CONSENT, old=invalid, key="confirm")
        assert second["totalModelCalls"] == 0 and len(calls) == 1
        job = await svc.store.get(p.owner, "feedback_jobs", second["runId"])
        assert job["confirmed_from"] == first["runId"]
        assert job["request"] == {
            "videoId": 1001,
            "sources": ["COMMENT", "DANMAKU"],
            "start": start.isoformat(),
            "end": end.isoformat(),
        }
        doc = job["report"]
        assert doc["scope"]["grounding"] == "FEEDBACK_ONLY" and doc["scope"]["report_focus"] == "字幕"
        assert doc["videoDetails"] is None and doc["scope"]["feedback_only_confirmed"]
        with pytest.raises(AgentError, match="CLARIFICATION_CONFLICT"):
            await submit(svc, p, CONSENT, old=first)


async def test_narrow_sources_and_implicit_reply_do_not_widen_scope():
    async with session() as (svc, p):
        first = await submit(svc, p, "给视频1001生成评论报告")
        assert first["status"] == "NEEDS_INPUT" and "只看评论" in first["clarification"]
        wrong = await submit(svc, p, CONSENT, old=first)
        assert wrong["status"] == "NEEDS_INPUT"
        final = await submit(svc, p, "只看评论", sessionId=wrong["sessionId"])
        assert final["status"] == "SUCCEEDED"
        job = await svc.store.get(p.owner, "feedback_jobs", final["runId"])
        assert job["request"]["sources"] == ["COMMENT"]


async def test_revoke_cancel_and_tamper(monkeypatch):
    async with session() as (svc, p):
        first = await submit(svc, p)
        bob = await svc.bridge.principal("demo-bob")
        with pytest.raises(AgentError, match="SESSION_NOT_FOUND"):
            await submit(svc, bob, CONSENT, old=first)
        with monkeypatch.context() as m:

            async def deny(*args, **kwargs):
                raise AgentError("FORBIDDEN", 403)

            m.setattr(svc.bridge, "require", deny)
            denied = await submit(svc, p, CONSENT, old=first)
            assert denied["errorCode"] == "FORBIDDEN" and not denied["answer"]
        new = await submit(svc, p)
        cancel = await submit(svc, p, "取消", old=new)
        assert cancel["status"] == "SUCCEEDED" and not cancel["answer"]["evidenceIds"]
        again = await submit(svc, p)
        job = await svc.store.get(p.owner, "feedback_jobs", again["runId"])
        job["request"]["sources"] = ["COMMENT"]
        await svc.store.put(p.owner, "feedback_jobs", again["runId"], job)
        corrupt = await submit(svc, p, CONSENT, old=again)
        assert corrupt["errorCode"] == "INVALID_OPERATION_STATE"


async def test_visual_timeout_is_not_replayed_and_text_requires_consent(monkeypatch):
    from echoagent import video
    from echoagent.video.bridge import video as bridge

    called = []

    async def unavailable(*args, **kw):
        called.append("vision")
        raise AgentError("VIDEO_MODEL_TIMEOUT", 503)

    monkeypatch.setattr(video, "analyze", unavailable)

    def plan(req):
        called.append("analysis")
        body = json.loads(req.content)
        assert "tools" not in body
        result = {
            "role": "assistant",
            "content": json.dumps(
                {
                    "topics": [
                        {
                            "members": ["C:1"],
                            "title": "字幕",
                            "observation": "字幕太小",
                            "recommendation": "放大字幕",
                        }
                    ]
                }
            ),
        }
        return httpx.Response(200, json={"choices": [{"message": result}], "usage": {"total_tokens": 23}})

    async with session(
        httpx.MockTransport(plan),
        model_url="https://local.invalid",
        model_name="test",
        model_token="fake",
        model_first=True,
    ) as (svc, p):
        v = bridge(svc)
        monkeypatch.setattr(v, "demo", False)
        monkeypatch.setattr(v, "require_models", lambda: None)

        async def source(*args):
            return {"videoId": 1001, "sourceVersion": "1" * 64, "durationMs": 31000}

        monkeypatch.setattr(v, "source", source)
        first = await submit(svc, p)
        assert first["status"] == "NEEDS_INPUT" and called == ["vision"]
        final = await submit(svc, p, CONSENT, old=first)
        assert called == ["vision", "analysis"]
        assert final["status"] == "SUCCEEDED" and final["totalModelCalls"] == 1


async def test_reversed_range_and_source_change_rejected():
    async with session() as (svc, p):
        start, end = window()
        invalid = await submit(svc, p, f"请分析视频1001从{end}到{start}的弹幕和评论，生成观众反馈报告")
        assert invalid["errorCode"] == "INVALID_ANALYSIS_RANGE"
        first = await submit(svc, p)
        changed = await submit(
            svc, p, CONSENT, old=first, context={"videoId": "1001", "sourceVersion": "3" * 64}
        )
        assert changed["errorCode"] == "VIDEO_VERSION_CHANGED"


async def test_explicit_text_report_does_not_consult_visual_adapter(monkeypatch):
    from echoagent import video

    async def never(*args, **kwargs):
        pytest.fail("Creator explicitly opted out of visual grounding")

    monkeypatch.setattr(video, "analyze", never)
    async with session() as (svc, p):
        result = await submit(svc, p, REPORT + "，只看评论和弹幕。")
        assert result["status"] == "SUCCEEDED"
        job = await svc.store.get(p.owner, "feedback_jobs", result["runId"])
        assert job["report"]["scope"]["feedback_only_confirmed"]
        assert job["report"]["videoDetails"] is None
