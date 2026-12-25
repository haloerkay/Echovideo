"""HTTP traces exercised with the repository's own Trace Studio modules and a local mock model."""

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from echoagent import telemetry
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.model import Usage
from echoagent.service import Service
from echoagent.trace_metrics import response_metrics

AUTH = {"Authorization": "Bearer demo"}
OTHER = {"Authorization": "Bearer other"}
BASE = "/api/agent"


def read(client, message):
    url = client.post(BASE + "/runs", json={"message": message}).raise_for_status().headers["location"]
    assert client.get(url + "/events").text.count("event:DONE") == 1
    run = client.get(url).raise_for_status().json()
    assert run["status"] == "SUCCEEDED"
    trace = BASE + "/traces/" + run["traceId"]
    result = client.get(trace).raise_for_status()
    assert result.headers["cache-control"] == "no-store"
    return url, trace, result.json()


def test_rule_tool_detail_integrity_and_visibility(tmp_path, monkeypatch):
    cfg = Settings(database="sqlite+aiosqlite:///" + str(tmp_path / "replay.db"))
    with TestClient(build_app(cfg), headers=AUTH) as c:
        url, trace, spans = read(c, "查询视频1001昨天的弹幕数")
        assert len(spans) == 2
        tool = spans[1]["attributes"]
        assert tool["node.type"] == "TOOL" and tool["tool.name"] == "query_video_metrics"
        assert tool["timing.kind"] == "COMPLETION_ONLY" and spans[1]["durationNanos"] == 0
        rec = c.get(trace + "/records").json()[1]
        assert rec["content_ref"] == rec["tool_output_ref"] == tool["detail.output_ref"]
        assert rec["tool_input_state"] == "NOT_CAPTURED" and rec["tool_output"] is None
        data_url = url + "/trace-payloads/" + rec["content_ref"]
        response = c.get(data_url).raise_for_status()
        doc = response.json()
        assert doc["state"] == "COMPLETE" and doc["value"]["capture"] == "METADATA_ONLY"
        assert doc["value"]["tool.name"] == "query_video_metrics"
        root = c.get(
            url + "/trace-payloads/" + spans[0]["attributes"]["detail.output_ref"]
        ).raise_for_status()
        old = json.dumps(root.json()["value"], sort_keys=True, separators=(",", ":")).encode()
        old_ref = f"{spans[0]['spanId']}/output/{len(old)}/{hashlib.sha256(old).hexdigest()}"
        assert c.get(url + "/trace-payloads/" + old_ref).content == old
        assert response.headers["x-content-type-options"] == "nosniff"
        sid, direction, size, digest = rec["content_ref"].split("/")
        assert sid == spans[1]["spanId"] and direction == "output"
        assert int(size) == len(response.content) and hashlib.sha256(response.content).hexdigest() == digest
        for path in (trace, trace + "/records", data_url):
            assert c.get(path, headers=OTHER).status_code == 404
        for incorrect in (
            data_url + "a",
            data_url.replace("/output/", "/input/"),
            data_url.replace(sid, spans[0]["spanId"]),
        ):
            assert c.get(incorrect).status_code == 404
        assert c.get(BASE + "/traces/not-a-trace").status_code == 400
        _, _, faq = read(c, "你能做什么")
        assert faq[-1]["attributes"]["faq.hit"] is True
    with TestClient(build_app(cfg), headers=AUTH) as c:
        assert c.get(trace).json() == spans and c.get(data_url).content == response.content

        async def revoke(*_, **__):
            raise AgentError("FORBIDDEN", 403)

        monkeypatch.setattr(c.app.state.service.bridge, "require", revoke)
        for path in (trace, trace + "/records", data_url):
            assert c.get(path).status_code == 403


def dispatch():
    calls = []

    def reply(request):
        payload = json.loads(request.content)
        chosen = len(calls)
        calls.append(True)
        if chosen == 0:
            name, args = "read_skill", {"name": "video-metrics"}
        elif chosen == 1:
            msg = payload["messages"][0]["content"]
            day = json.loads(msg[msg.index("{") :])["confirmed_conditions"]["dates"][0]
            name, args = "query_video_metrics", dict(video_id=1001, metric="bullet_count", date=day)
        if chosen < 2:
            function = dict(name=name, arguments=json.dumps(args))
            doc = {"tool_calls": [dict(type="function", id="secret-proposal-id", function=function)]}
        else:
            doc = {"content": "secret-body"}
        tokens = {
            "total_tokens": 9,
            "prompt_tokens": 6,
            "completion_tokens": 3,
            "prompt_cache_hit_tokens": 4,
            "prompt_cache_miss_tokens": 2,
        }
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", **doc}}], "usage": tokens}
        )

    return httpx.MockTransport(reply)


@pytest.fixture
def native():
    settings = Settings(
        model_url="https://model.invalid", model_name="demo", model_first=True, model_token="secret-provider"
    )
    with TestClient(build_app(settings, dispatch()), headers=AUTH) as c:
        url, trace, spans = read(c, "视频1001昨天有多少条弹幕")
        receipts = [
            c.get(url + "/trace-payloads/" + span["attributes"]["detail.output_ref"])
            .raise_for_status()
            .json()
            for span in spans
        ]
        body = json.dumps(
            [spans, receipts, c.get(trace + "/records").json(), telemetry.otlp(spans)], ensure_ascii=False
        )
        assert "secret-" not in body and "昨天" not in body
        return spans


def test_native_receipts_do_not_double_count_completed_events(native):
    root, *children = [s["attributes"] for s in native]
    assert [a["node.type"] for a in children] == ["MODEL"] * 3 + ["TOOL"] * 2
    assert [a.get("model.validation") for a in children[:3]] == ["ADMITTED", "ADMITTED", None]
    assert [a["model.decision"] for a in children[:3]] == ["CALL_TOOL", "CALL_TOOL", "FINAL_ANSWER"]
    assert (
        root["usage.complete"] and root["usage.total_tokens"] == 27 and root["usage.cache_hit_tokens"] == 12
    )
    assert children[-2]["skill.name"] == "video-metrics"
    assert children[-1]["tool.call_id"] != children[-2]["tool.call_id"]


@pytest.mark.skipif(shutil.which("node") is None, reason="Trace Studio modules require Node")
def test_real_vue_trace_studio_projects_calls_and_metrics(native):
    script = """
    import assert from 'node:assert/strict'
    import {readFileSync} from 'node:fs'
    import {parseTraceFile} from './trace-data.mjs'
    import {buildTracePresentation, modelInvocations} from './trace-presentation.mjs'
    import {runInspectorSummary} from './trace-inspector.mjs'
    const [trace] = parseTraceFile(readFileSync(0,'utf8'))
    const cards = buildTracePresentation(trace.nodes)
    const summary = runInspectorSummary(trace, cards)
    assert.equal(trace.totalTokens, 27)
    assert.equal(trace.foregroundModelCalls, 3)
    assert.equal(summary.modelCalls, 3)
    assert.equal(summary.modelDetails.cacheMisses, 6)
    assert.equal(summary.modelDetails.cacheHits, 12)
    assert.equal(summary.modelDetails.toolCalls, 2)
    assert.equal(summary.modelDetails.skillCalls, 1)
    const model = cards.cards.find(card => card.cardKind === 'model')
    const [first] = modelInvocations(model, cards)
    assert.equal(first.skill, 'video-metrics')
    assert.ok(first.toolId && first.outputRef)
    """
    base = Path(__file__).resolve().parents[2] / "EchoVideo/front/src/trace"
    subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=base,
        input=json.dumps(native),
        text=True,
        check=True,
        timeout=15,
    )


def test_sse_timings_ignore_empty_deltas_and_never_export_content():
    def reply(req):
        frames = [
            {"choices": [{"delta": delta}]}
            for delta in (
                {},
                {"role": "assistant"},
                {"reasoning_content": "secret-thinking"},
                {"content": "secret-content"},
            )
        ]
        frames += [{"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"total_tokens": 11}}]
        data = "".join("data: " + json.dumps(f) + "\n\n" for f in frames) + "data: [DONE]\n\n"
        return httpx.Response(200, text=data, headers={"content-type": "text/event-stream"})

    cfg = Settings(
        model_url="https://model.invalid", model_name="demo", model_stream=True, model_token="secret-provider"
    )
    with TestClient(build_app(cfg, httpx.MockTransport(reply)), headers=AUTH) as c:
        _, _, spans = read(c, "hello")
        assert "secret-" not in json.dumps(spans)
        root, child = [s["attributes"] for s in spans]
        assert not root["usage.complete"] and "usage.input_tokens" not in root
        assert child["model.streaming"] and 0 <= child["model.first_token_ms"] <= child["model.response_ms"]
        assert child["model.total_tokens"] == 11 and child["model.input_tokens"] is None
    span = {}
    response_metrics(
        span,
        {"tool_calls": [{"function": {"name": "secret-invalid"}}]},
        {"prompt_cache_hit_tokens": True},
        True,
    )
    assert span == {}


async def test_run_status_does_not_mask_unfinished_or_failed_children():
    svc = Service(Settings())
    await svc.start()
    try:
        user = await svc.bridge.principal("demo")
        row, _ = await svc.ledger.admit(user, {"message": "question"}, None)
        rid = row["snapshot"]["runId"]
        await svc.ledger.transition(user.owner, rid, "QUEUED", "RUNNING")
        call_id = await svc.ledger.tool(user.owner, rid, "query_video_metrics", "start")
        pending = telemetry.render(await svc.record(user, rid))[0][-1]
        assert pending["attributes"]["node.status"] == "RUNNING" and "payload" not in pending
        obs = dict(model="test", start=pending["startTimeUnixNano"], state="UNKNOWN", result="ERROR")
        await svc.ledger.audit(user.owner, rid, Usage(calls=1, observations=[obs]))
        await svc.ledger.tool(user.owner, rid, "query_video_metrics", "error", call_id)
        row = await svc.record(user, rid)
        root, model, failed = telemetry.render(row)[0]
        assert root["status"] == model["status"] == "UNSET"
        assert model["attributes"]["node.status"] == "RUNNING" and "payload" not in model
        assert failed["spanId"] == pending["spanId"] and failed["attributes"]["node.status"] == "FAILED"
        row["toolSpans"] *= 1999
        with pytest.raises(AgentError) as e:
            telemetry.render(row)
        assert e.value.status == 413
    finally:
        await svc.close()
