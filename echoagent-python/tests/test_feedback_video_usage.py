"""Exercise the real HTTP meters and durable feedback recovery without external requests."""

import json
from types import SimpleNamespace

import httpx
import pytest

from echoagent import video
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service
from echoagent.video.analysis import provider


@pytest.mark.parametrize("native", [False, True], ids=["direct", "native"])
@pytest.mark.parametrize("visual_tokens", [201, None, 62000], ids=["billed", "fallback", "over_budget"])
async def test_video_meter_survives_feedback_reauthorization_and_restart(
    tmp_path, monkeypatch, native, visual_tokens
):
    settings = Settings(
        database=f"sqlite+aiosqlite:///{tmp_path}/feedback.db",
        model_first=native,
        model_name="offline",
        model_url="https://planner.invalid",
        model_token="synthetic",
    )
    expired = False
    calls = []

    def handler(request):
        if request.url.host == "media.invalid":
            calls.append(request.url.path)
            if request.url.path == "/vision" and visual_tokens is None:
                return httpx.Response(503)
            tokens = 111 if request.url.path == "/asr" else visual_tokens
            return httpx.Response(200, json={"usage": {"total_tokens": tokens}})
        assert request.url.host == "planner.invalid"
        payload = json.loads(request.content)
        msg = {"role": "assistant"}
        if "tools" in payload:
            name, args = [
                ("read_skill", {"name": "audience-report"}),
                ("analyze_video_content", {"video_id": 1001}),
            ][len(calls)]
            calls.append(name)
            msg["tool_calls"] = [
                {
                    "id": str(len(calls)),
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
            ]
        else:
            calls.append("analysis")
            msg["content"] = json.dumps(
                {"topics": [dict(title="字幕", observation="字幕小", recommendation="放大", members=["C:1"])]}
            )
        return httpx.Response(200, json={"choices": [{"message": msg}], "usage": {"total_tokens": 41}})

    real_analyze = video.analyze

    async def billed_analyze(svc, *args, **kwargs):
        nonlocal expired
        facts = await real_analyze(svc, *args, **kwargs)
        media = SimpleNamespace(svc=svc, endpoint="https://media.invalid", key="mock")
        await provider(media, "/asr", json={})
        try:
            await provider(media, "/vision", json={})
        finally:
            expired = True
        return facts

    monkeypatch.setattr(video, "analyze", billed_analyze)
    svc = Service(settings, httpx.MockTransport(handler))
    await svc.start()
    p = await svc.bridge.principal("demo")
    require = svc.bridge.require

    async def guard(*args, **kwargs):
        if expired:
            raise AgentError("AUTH_CONTEXT_EXPIRED")
        await require(*args, **kwargs)

    monkeypatch.setattr(svc.bridge, "require", guard)
    try:
        snap = await svc.create(p, {"message": "视频1001结合画面生成观众反馈报告"}, None)
        rid = snap["runId"]
        await svc.inflight[rid]
        job = await svc.store.get(p.owner, "feedback_jobs", rid)
        assert job["phase"] == "WAITING_AUTH"
        media_cost = 111 + (visual_tokens or 8192)
        assert job["video_usage"] == [2, media_cost]
        assert not job.get("video_reserved")
    finally:
        await svc.close()

    restored = Service(settings, httpx.MockTransport(handler))
    await restored.start()
    try:
        await restored.resume(p, rid)
        await restored.inflight[rid]
        row = await restored.record(p, rid)
        snap = row["snapshot"]
        assert calls.count("/asr") == calls.count("/vision") == 1
        if visual_tokens == 62000:
            assert snap["errorCode"] == "MODEL_TOKEN_BUDGET_EXCEEDED"
            assert "analysis" not in calls
        else:
            assert snap["status"] == "SUCCEEDED"
            assert snap["totalModelCalls"] == len(calls) == (5 if native else 3)
            assert row["usage"] == media_cost + 41 * (len(calls) - 2)
    finally:
        await restored.close()
