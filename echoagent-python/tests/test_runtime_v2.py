"""Reproducible protocol and failure checks. No chargeable provider calls."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from echoagent import telemetry
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service
from echoagent.stream import assemble

AUTH = {"Authorization": "Bearer demo"}
BASE = "/api/agent"


def document(name="model-a"):
    return {
        "defaultModel": "a",
        "models": [
            dict(
                id="a",
                label="默认",
                baseUrl="https://a.invalid",
                model=name,
                maxTokens=2000,
                keyEnv="MODEL_KEY_A",
                enabled=True,
            ),
            dict(
                id="b",
                label="另一个",
                baseUrl="https://b.invalid/v1",
                model="model-b",
                maxTokens=1700,
                keyEnv="MODEL_KEY_B",
                enabled=True,
            ),
            dict(id="c", label="关闭", enabled=False),
        ],
    }


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    monkeypatch.setenv("MODEL_KEY_A", "secret-one")
    monkeypatch.setenv("MODEL_KEY_B", "secret-two")
    target = tmp_path / "catalog.json"
    target.write_text(json.dumps(document()))
    return target


def mock(req):
    data = json.loads(req.content)
    assert data["model"].startswith("model-")
    assert req.headers["authorization"] == (
        "Bearer secret-one" if req.url.host == "a.invalid" else "Bearer secret-two"
    )
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"role": "assistant", "content": data["model"]}}],
            "usage": {"total_tokens": 25},
        },
    )


async def submit(svc, p, ident):
    s = await svc.create(p, {"message": "给我一些灵感", "modelId": ident}, None)
    return s["runId"]


async def test_catalog_rotation_concurrent_selection_and_pinning(catalog):
    svc = Service(Settings(model_catalog=str(catalog)), httpx.MockTransport(mock))
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        assert len(svc.registry.choices()) == 2
        old = svc.registry.select("a")
        async with svc.store.transaction() as tx:
            assert not await tx.get("_", "schema", "unused")
        await svc.slots.acquire()
        try:
            r1, r2 = await asyncio.gather(submit(svc, p, "a"), submit(svc, p, "b"))
            catalog.write_text(json.dumps(document("model-new")))
            assert svc.registry.select("a") != old
            assert svc.registry.restore({"choice": old}).name == "model-a"
        finally:
            svc.slots.release()
        r3 = await submit(svc, p, "a")
        await asyncio.gather(*list(svc.inflight.values()))
        rows = [await svc.record(p, r) for r in (r1, r2, r3)]
        assert [r["snapshot"]["answer"]["text"] for r in rows] == ["model-a", "model-b", "model-new"]
        assert "secret-one" not in json.dumps(rows)
        catalog.write_text("{")
        with pytest.raises(AgentError, match="MODEL_CATALOG_INVALID"):
            svc.registry.select("a")
        assert svc.registry.restore(rows[1]).name == "model-b"
    finally:
        await svc.close()


async def test_restart_missing_revision_stops_before_call(catalog, tmp_path):
    conf = Settings(model_catalog=str(catalog), database="sqlite+aiosqlite:///" + str(tmp_path / "runs.db"))
    svc = Service(conf)
    await svc.start()
    p = await svc.bridge.principal("demo")
    row, _ = await svc.ledger.admit(p, {"message": "what"}, None, svc.registry.select(None))
    await svc.close()
    catalog.write_text(json.dumps(document("changed")))
    second = Service(conf)
    try:
        await second.start()
        snap = await second.owned(p, row["snapshot"]["runId"])
        assert snap["errorCode"] == "MODEL_REVISION_UNAVAILABLE"
        assert snap["modelCalls"] == 0
    finally:
        await second.close()


def stream(*deltas, reason="stop", done=True):
    packets = [dict(choices=[{"delta": delta}]) for delta in deltas]
    packets.append(dict(choices=[{"delta": {}, "finish_reason": reason}]))
    packets.append(dict(choices=[], usage={"total_tokens": 33}))
    result = "".join("data: " + json.dumps(part, ensure_ascii=False) + "\n\n" for part in packets)
    return httpx.Response(
        200,
        content=(result + ("data: [DONE]\n\n" if done else "")).encode(),
        headers={"Content-Type": "text/event-stream"},
    )


async def test_fragmented_calls_and_truncation():
    first = {
        "index": 0,
        "id": "call-one",
        "type": "function",
        "function": {"name": "read_", "arguments": '{"name":'},
    }
    last = {"index": 0, "function": {"name": "skill", "arguments": '"video-metrics"}'}}
    result = await assemble(stream({"tool_calls": [first]}, {"tool_calls": [last]}, reason="tool_calls"))
    msg = result["choices"][0]["message"]
    assert msg["tool_calls"][0]["function"] == {"name": "read_skill", "arguments": '{"name":"video-metrics"}'}
    for rsp in (stream({"content": "partial"}, done=False), stream({"content": "partial"}, reason="length")):
        with pytest.raises(AgentError, match="INCOMPLETE_MODEL_RESPONSE"):
            await assemble(rsp)


def test_live_http_stream_trace_and_redaction(catalog, tmp_path):
    folder = tmp_path / "trace"
    exported = []

    def provider(req):
        if req.url.host == "otel.invalid":
            exported.append(json.loads(req.content))
            return httpx.Response(200, json={})
        assert json.loads(req.content)["stream"] is True
        return stream({"reasoning_content": "not for client"}, {"content": "hello "}, {"content": "world"})

    conf = Settings(
        model_catalog=str(catalog),
        model_stream=True,
        trace_dir=str(folder),
        otlp_url="https://otel.invalid/v1/traces",
    )
    with TestClient(build_app(conf, httpx.MockTransport(provider)), headers=AUTH) as c:
        assert len(c.get(BASE + "/models").json()) == 2
        assert c.post(BASE + "/runs", json={"message": "hi", "modelId": "c"}).status_code == 400
        url = c.post(BASE + "/runs", json={"message": "私密样本"}).headers["Location"]
        data = c.get(url + "/events").text
        assert "event:TEXT_DELTA" in data and "hello world" in data and "not for client" not in data
        tid = c.get(url).json()["traceId"]
        spans = c.get(BASE + "/traces/" + tid).json()
        records = c.get(BASE + "/traces/" + tid + "/records").json()
        assert len(spans) == len(records) == 2
        assert spans[1]["parentSpanId"] == spans[0]["spanId"]
        assert records[1]["token_usage"]["total"] == 33 and records[1]["schema_version"] == "1.0"
        assert spans[0]["schemaVersion"] == "1.1"
    payload = (folder / (tid + ".jsonl")).read_text()
    assert exported and len(exported[0]["resourceSpans"][0]["scopeSpans"][0]["spans"]) == 2
    for value in ("secret-one", "私密样本", "not for client", "hello world"):
        assert value not in payload and value not in json.dumps(exported, ensure_ascii=False)


async def test_file_vault_private_tamper_and_collection(tmp_path):
    svc = Service(Settings(artifact_dir=str(tmp_path / "objects")))
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        s = await svc.create(p, {"message": "给视频1001生成观众反馈报告"}, None)
        rid = s["runId"]
        await svc.inflight[rid]
        old = (await svc.store.get(p.owner, "artifacts", rid))["items"][0]
        assert "content" not in old and not await svc.store.scan("_", "object_gc")
        path = tmp_path / "objects" / old["_private"]["key"]
        assert path.exists()
        assert (await svc.artifact(p, rid, old["id"]))["content"]
        with pytest.raises(AgentError, match="ARTIFACT_UNAVAILABLE"):
            await svc.vault.read("other", rid, old)
        path.write_bytes(b"tampered")
        with pytest.raises(AgentError, match="ARTIFACT_UNAVAILABLE"):
            await svc.artifact(p, rid, old["id"])
        await svc.ledger.delete_session(p.owner, s["sessionId"])
        await svc.vault.sweep()
        assert not path.exists()
    finally:
        await svc.close()


async def test_telemetry_export_offline_retains_outbox(tmp_path):
    def offline(req):
        return httpx.Response(503)

    svc = Service(Settings(otlp_url="https://otel.invalid/v1/traces"), httpx.MockTransport(offline))
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        rid = (await svc.create(p, {"message": "你能做什么"}, None))["runId"]
        await svc.inflight[rid]
        await telemetry.flush(svc)
        assert (await svc.store.get("_", "trace_outbox", rid))["attempts"] == 1
        assert (await svc.owned(p, rid))["status"] == "SUCCEEDED"
    finally:
        await svc.close()


def test_discovery_single_default_and_negative_cache(catalog):
    seen = []

    def fetch(request):
        seen.append(str(request.url))
        if request.url.host == "b.invalid":
            return httpx.Response(503)
        assert request.headers["authorization"] == "Bearer secret-one"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "model-a", "name": "Model A", "context_window": 8192, "max_output_tokens": True},
                    {"id": "model-a", "name": "ignored"},
                    {"id": "bad id"},
                ]
            },
        )

    with TestClient(
        build_app(Settings(model_catalog=str(catalog), model_discovery=True), httpx.MockTransport(fetch)),
        headers=AUTH,
    ) as c:
        path = BASE + "/models/metadata"
        data = c.get(path).json()
        assert len(data) == 1 and data[0]["contextWindow"] == 8192 and data[0]["provider"] == "compatible"
        assert data[0]["maxOutputTokens"] is None and c.get(path).json() == data
        catalog.write_text(json.dumps({**document(), "defaultModel": "b"}))
        assert c.get(path).json() == c.get(path).json() == []
        assert seen == ["https://a.invalid/models", "https://b.invalid/v1/models"]


def test_failed_model_audit_and_replay_even_after_catalog_loss(catalog):
    attempts = []

    def fail(req):
        attempts.append(req.url.path)
        raise httpx.ReadTimeout("test")

    with TestClient(
        build_app(Settings(model_catalog=str(catalog)), httpx.MockTransport(fail)), headers=AUTH
    ) as c:

        def submit():
            return c.post(BASE + "/runs", json={"message": "hi"}, headers={"Idempotency-Key": "retry-me"})

        response = submit()
        url = response.headers["Location"]
        assert c.get(url + "/events").text.count("event:DONE") == 1
        row = c.get(url).json()
        assert row["status"] == "FAILED" and row["modelCalls"] == 1
        assert row["executionPolicy"]["foreground"]["tokenLimit"] == 64000
        assert row["traceId"] == response.headers["X-Trace-ID"]
        span = c.get(BASE + "/traces/" + row["traceId"]).json()[1]
        assert span["status"] == "ERROR" and span["attributes"]["model.usage_state"] == "UNKNOWN"
        catalog.unlink()
        assert submit().json() == row and len(attempts) == 1
        assert c.post(BASE + "/runs", json={"message": "hi"}).status_code == 503


@pytest.mark.parametrize("mismatch", [True, False])
async def test_unsafe_feedback_job_not_resumed(tmp_path, mismatch):
    cfg = Settings(database="sqlite+aiosqlite:///" + str(tmp_path / "db"))
    svc = Service(cfg)
    await svc.start()
    p = await svc.bridge.principal("demo")
    row, _ = await svc.ledger.admit(p, {"message": "视频1001观众反馈报告"}, None)
    rid = row["snapshot"]["runId"]
    await svc.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
    await svc.ledger.transition(p.owner, rid, "RUNNING", "WAITING_OPERATION")
    job = dict(
        job_id="other" if mismatch else rid,
        workflow="feedback-v2",
        phase="ANALYZING",
        request={"videoId": "1001"},
        pending_call="unverified",
    )
    await svc.store.put(p.owner, "feedback_jobs", rid, job)
    await svc.close()
    svc = Service(cfg)
    try:
        await svc.start()
        code = (await svc.owned(p, rid))["errorCode"]
        assert code == ("INVALID_OPERATION_STATE" if mismatch else "OPERATION_RESULT_UNKNOWN")
        assert not svc.inflight
    finally:
        await svc.close()
