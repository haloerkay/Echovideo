"""Exercise runtime scenarios as transitions, not chat requests for simulated outcomes."""

import asyncio
import json
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.model import TOKEN_LIMIT
from echoagent.service import Service
from echoagent.video import analyze
from echoagent.video.bridge import video

BASE = "/api/agent"
AUTH = {"Authorization": "Bearer demo"}


def submit(client, body):
    response = client.post(BASE + "/runs", json=body, headers={"Idempotency-Key": "eval.v4"})
    assert response.status_code == 202
    return response.headers["location"]


def events(client, path, cursor=0):
    replay = client.get(path + "/events", headers={"Last-Event-ID": str(cursor)}).raise_for_status()
    rows = [json.loads(line[5:]) for line in replay.iter_lines() if line.startswith("data:")]
    assert [r["sequence"] for r in rows] == list(range(cursor + 1, cursor + len(rows) + 1))
    return rows


def test_runtime_restore(tmp_path):
    """A fresh app loads the same report, evidence and suffix of the event stream."""
    settings = Settings(database=f"sqlite+aiosqlite:///{tmp_path / 'eval.sqlite'}")
    body = {"message": "给视频1001做一份观众反馈报告"}
    with TestClient(build_app(settings), headers=AUTH) as c:
        path = submit(c, body)
        rows = events(c, path)
        kinds = [row["type"] for row in rows]
        assert kinds.count("DONE") == kinds.count("ARTIFACT_READY") == 1 and kinds[-1] == "DONE"
        cursor = rows[kinds.index("ARTIFACT_READY")]["sequence"]
        snap = c.get(path).raise_for_status().json()
        assert snap["status"] == "SUCCEEDED"
        evidence = path + "/evidence/" + snap["answer"]["evidenceIds"][0]
        report = rows[cursor - 1]["data"]["url"]
        assert report.startswith(path + "/reports/")
        resources = [path, evidence, report, report + "/json", path + "/artifacts"]
        saved = {url: c.get(url).raise_for_status().content for url in resources}
        assert json.loads(saved[evidence])["runId"] == snap["runId"]
        assert json.loads(saved[report + "/json"])["originalSearchPool"]
    with TestClient(build_app(settings)) as c:
        for url in [*resources, path + "/events"]:
            assert c.get(url).status_code == 401
            assert c.get(url, headers={"Authorization": "Bearer other"}).status_code == 404
        c.headers.update(AUTH)
        assert submit(c, body) == path
        assert rows[:cursor] + events(c, path, cursor) == rows
        assert events(c, path, len(rows)) == []
        assert events(c, path) == rows
        for url, expected in saved.items():
            assert c.get(url).raise_for_status().content == expected


@pytest.mark.parametrize("usage", ["exhausted", "omitted"])
def test_runtime_budget(usage):
    calls = []

    def model(request):
        calls.append(request.url.path)
        assert len(calls) == 1
        msg = {"role": "assistant", "content": "好的。"}
        data = {"choices": [{"message": msg}]}
        if usage == "exhausted":
            # A valid first step consumes the allowance. The next request
            # must be rejected before the adapter can send it.
            data["usage"] = {"total_tokens": TOKEN_LIMIT}
            msg["content"] = None
            msg["tool_calls"] = [
                {
                    "id": "plan-1",
                    "type": "function",
                    "function": {
                        "name": "read_skill",
                        "arguments": json.dumps({"name": "resource-discovery"}),
                    },
                }
            ]
        return httpx.Response(200, json=data)

    settings = Settings(model_name="offline", model_url="https://local.invalid/v1", model_token="unused")
    with TestClient(build_app(settings, httpx.MockTransport(model)), headers=AUTH) as c:
        body = {"message": "给我一点灵感"}
        path = submit(c, body)
        rows = events(c, path)
        snap = c.get(path).raise_for_status().json()
        assert snap["totalModelCalls"] == 1
        assert [e["type"] for e in rows].count("DONE") == 1 and rows[-1]["type"] == "DONE"
        spans = c.get(BASE + "/traces/" + snap["traceId"]).raise_for_status().json()
        ledger = spans[0]["attributes"]["budgetTokens"]
        model_states = [s["attributes"]["model.usage_state"] for s in spans if s["name"] == "agent.model"]
        if usage == "exhausted":
            assert snap["status"] == "FAILED" and snap["errorCode"] == "MODEL_TOKEN_BUDGET_EXCEEDED"
            assert snap["answer"] is None and ledger == TOKEN_LIMIT and model_states == ["REPORTED"]
            assert any(s["name"] == "agent.tool" and s["status"] == "OK" for s in spans)
        else:
            assert snap["status"] == "SUCCEEDED" and ledger > 0 and model_states == ["UNKNOWN"]
        assert submit(c, body) == path and events(c, path) == rows
        assert calls == ["/v1/chat/completions"]


async def test_metric_outage(monkeypatch):
    async def unavailable(day):
        raise AgentError("BUSINESS_UNAVAILABLE", 503)

    app = build_app(Settings())
    async with app.router.lifespan_context(app):
        svc = app.state.service
        monkeypatch.setattr(svc.bridge, "demo_metric", unavailable)
        p = await svc.bridge.principal("demo")
        rid = (await svc.create(p, {"message": "查询视频1001昨天的弹幕数"}, None))["runId"]
        if worker := svc.inflight.get(rid):
            await worker
        row = await svc.record(p, rid)
        snap = row["snapshot"]
        assert snap["status"] == "FAILED" and snap["errorCode"] == "BUSINESS_UNAVAILABLE"
        assert snap["answer"] is None and not row["evidence"]


async def test_revoked_shared_reader(monkeypatch):
    """Two credentials of the same owner join one flight. Only the waiter loses access."""
    svc = Service(Settings())
    await svc.start()
    release = asyncio.Event()
    tasks = []
    try:
        actor = await svc.bridge.principal("demo")
        reader = replace(actor, token="renewed-demo")
        v = video(svc)
        source, sample = v.source, v.sample
        captured = asyncio.Event()
        n = 0

        async def authority(user, vid):
            if user == reader and release.is_set():
                raise AgentError("FORBIDDEN", 403)
            return await source(actor, vid)

        async def block(*args):
            nonlocal n
            n += 1
            captured.set()
            await release.wait()
            return await sample(*args)

        monkeypatch.setattr(v, "sample", block)
        monkeypatch.setattr(v, "source", authority)
        async with asyncio.timeout(5):
            tasks.append(asyncio.create_task(analyze(svc, actor, "1001")))
            await captured.wait()
            tasks.append(asyncio.create_task(analyze(svc, reader, "1001")))
            while 2 not in v.flight_readers.values():
                await asyncio.sleep(0.005)
            release.set()
            assert (await tasks[0])["videoId"] == 1001
            with pytest.raises(AgentError, match="FORBIDDEN"):
                await tasks[1]
            assert n == 1
    finally:
        release.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await svc.close()
