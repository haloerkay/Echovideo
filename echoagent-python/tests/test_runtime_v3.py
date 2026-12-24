"""Assertions at the provider boundary, before finalization and after disconnect."""

import asyncio
import json

import httpx
import pytest

from echoagent.config import Settings
from echoagent.service import Service


class Delayed(httpx.AsyncByteStream):
    def __init__(self, mode):
        self.mode = mode
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def __aiter__(self):
        yield b'data: {"choices":[{"delta":{"reasoning_content":"invisible","content":"Hello"}}]}\n\n'
        self.entered.set()
        await self.release.wait()
        if self.mode == "truncated":
            return
        if self.mode == "tool":
            yield b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"never"}]}}]}\n\n'
            return
        yield b'data: {"choices":[{"delta":{"content":"!"},"finish_reason":"stop"}]}\n\n'
        yield b'data: {"choices":[],"usage":{"total_tokens":32}}\n\ndata: [DONE]\n\n'


def settings(**kw):
    return Settings(
        model_name="synthetic",
        model_token="local-only",
        model_url="https://model.invalid/v1",
        model_stream=True,
        **kw,
    )


@pytest.mark.parametrize("mode", ["success", "cancel", "truncated", "tool", "buffered"])
async def test_boundaries(mode):
    delayed = Delayed(mode)
    requests = []

    async def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=delayed)

    svc = Service(settings(live_chat=mode != "buffered"), httpx.MockTransport(handle))
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        run = await svc.create(p, {"message": "你好"}, "greeting")
        rid = run["runId"]
        worker = svc.inflight[rid]
        await asyncio.wait_for(delayed.entered.wait(), 3)
        row = await svc.record(p, rid)
        assert row["snapshot"]["answer"] is None
        assert "MODEL_SELECTED" in [e["type"] for e in row["events"]]
        assert row["liveMeter"]["calls"] == 1
        live = mode != "buffered"
        assert ("tools" not in requests[0]) == live
        assert [e["data"]["text"] for e in row["events"] if e["type"] == "TEXT_DELTA"] == (
            ["Hello"] if live else []
        )
        if mode == "cancel":
            await svc.ledger.stop(p.owner, rid, cancel=True)
        delayed.release.set()
        await worker
        final = await svc.record(p, rid)
        events = final["events"]
        assert "invisible" not in json.dumps(final)
        assert "liveMeter" not in final
        kinds = [e["type"] for e in events]
        assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
        assert kinds.count("TEXT_START") == kinds.count("TEXT_END") == kinds.count("DONE") == 1
        assert final["snapshot"]["totalModelCalls"] == 1
        assert len(requests) == 1
        if mode in ("success", "buffered"):
            assert kinds[-2:] == ["ANSWER", "DONE"]
            assert final["usage"] == 32
            assert "".join(e["data"]["text"] for e in events if e["type"] == "TEXT_DELTA") == "Hello!"
            assert final["snapshot"]["answer"]["text"] == "Hello!"
        else:
            assert kinds[-2:] == ["ABORT" if mode == "cancel" else "ERROR", "DONE"]
            assert final["snapshot"]["answer"] is None
            assert final["usage"] > 0 and final["observations"][0]["state"] == "UNKNOWN"
            assert "toolSpans" not in final
    finally:
        delayed.release.set()
        await svc.close()


async def test_tool_pairs_survive_reverse_completion():
    from echoagent.telemetry import render

    svc = Service(Settings())
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        row, _ = await svc.ledger.admit(p, {"message": "query"}, None)
        rid = row["snapshot"]["runId"]
        await svc.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
        pair = p.owner, rid, "query_video_metrics"
        a = await svc.ledger.tool(*pair, "start")
        b = await svc.ledger.tool(*pair, "start")
        await svc.ledger.tool(*pair, "error", b)
        await svc.ledger.tool(*pair, "success", a)
        spans, _ = render(await svc.record(p, rid))
        assert [s["status"] for s in spans if s["name"] == "agent.tool"] == ["OK", "ERROR"]
    finally:
        await svc.close()


async def test_unterminated_oversized_sse():
    from echoagent.contracts import AgentError
    from echoagent.stream import assemble

    class Flood(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(17):
                yield b"x" * 65536
            pytest.fail("read past ingress budget")

    with pytest.raises(AgentError, match="INVALID_MODEL_RESPONSE"):
        await assemble(httpx.Response(200, stream=Flood()))


async def test_unicode_crlf_across_chunks():
    from echoagent.stream import assemble

    class Fragments(httpx.AsyncByteStream):
        async def __aiter__(self):
            for value in 'data: {"choices":[{"delta":{"content":"你好"},"finish_reason":"stop"}]}\r\n\r\ndata: [DONE]\r\n'.encode():
                yield bytes([value])

    result = await assemble(httpx.Response(200, stream=Fragments()))
    assert result["choices"][0]["message"]["content"] == "你好"
