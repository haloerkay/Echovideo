import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.feedback.snapshot import compact


@asynccontextmanager
async def client(settings=None, responder=None):
    transport = httpx.MockTransport(responder) if responder else None
    app = build_app(settings or Settings(), transport)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="https://agent.example",
            transport=httpx.ASGITransport(app=app),
            headers={"Authorization": "Bearer demo"},
        ) as http,
    ):
        yield http, app.state.service


async def run(http, svc, message="生成反馈报告", **kwargs):
    response = await http.post(
        "/api/agent/runs", json={"message": message, "context": {"videoId": "1001"}, **kwargs}
    )
    assert response.status_code == 202, response.text
    rid = response.json()["runId"]
    if worker := svc.inflight.get(rid):
        await worker
    return await svc.owned(await svc.bridge.principal("demo"), rid)


async def test_report_endpoints_and_history_require_owner_and_integrity():
    async with client() as (http, svc):
        snap = await run(http, svc, "结合视频画面生成观众反馈报告")
        assert snap["status"] == "SUCCEEDED"
        rid = snap["runId"]
        url = "/api/agent/runs/" + rid
        artifact = (await http.get(url + "/artifacts")).json()[0]
        assert "content" not in artifact
        report = url + "/reports/" + artifact["id"]
        page = await http.get(report)
        assert page.status_code == 200 and "【模拟数据】" in page.text
        assert page.headers["Cache-Control"] == "no-store"
        assert page.headers["X-Content-Type-Options"] == "nosniff"
        assert "default-src 'none'" in page.headers["Content-Security-Policy"]
        data = (await http.get(report + "/json")).json()
        assert data["videoDetails"]["sampledAtMs"]
        assert data["schemaVersion"] == "feedback-report-json-v1"
        assert len(data["originalSearchPool"]) == data["method"]["raw"] == sum(data["daily"].values())
        assert data["method"]["eligible"] == data["method"]["confirmed_records"] == 6
        assert sum(data["playback"]["counts"]) + data["playback"]["omitted"] == 4
        assert (await http.get(url + "/analysis")).json()["phase"] == "READY"
        assert (await http.post(url + "/analysis/resume")).status_code == 400
        for path in (url + "/analysis", report, report + "/json"):
            assert (await http.get(path, headers={"Authorization": "Bearer other"})).status_code == 404
        history = await run(http, svc, "在刚才的报告里搜索“字幕”", sessionId=snap["sessionId"])
        assert "正文命中 2 条" in history["answer"]["text"]
        assert history["answer"]["evidenceIds"] != snap["answer"]["evidenceIds"]
        quote = await run(http, svc, "C:1 原文", sessionId=snap["sessionId"])
        assert "手机上字幕太小" in quote["answer"]["text"]
        owner = (await svc.bridge.principal("demo")).owner
        key, chunk = next(iter((await svc.store.scan(owner, "feedback_chunks")).items()))
        chunk["rows"][0]["text"] = "modified"
        await svc.store.put(owner, "feedback_chunks", key, chunk)
        assert (await http.get(report + "/json")).json()["code"] == "STORAGE_CORRUPT"


async def test_hot_comments_and_position_metrics():
    async with client() as (http, svc):
        snap = await run(http, svc, "前三条热评")
        text = snap["answer"]["text"]
        assert text.index("C:1") < text.index("C:2") < text.index("C:3")
        assert "D:1" not in text and "C:4" not in text
        trend = await run(http, svc, "弹幕最密集的片段")
        assert "位置未知 1 条" in trend["answer"]["text"]


class Bridge:
    def __init__(self, text="请放大字幕<script>alert(1)</script>", invalid_ref=False):
        self.text = text
        self.invalid_ref = invalid_ref
        self.exports = 0
        self.calls = 0
        self.expire = False
        self.revoked = False

    def __call__(self, request):
        if request.url.path.endswith("/chat/completions"):
            self.calls += 1
            assert request.headers["Authorization"] == "Bearer model-token"
            assert b"demo" not in request.content and b"userId" not in request.content
            output = {
                "topics": [
                    {
                        "members": ["C:999" if self.invalid_ref else "C:7"],
                        "title": "字幕",
                        "observation": "<script>unsafe()</script>",
                        "recommendation": "检查清晰度",
                    }
                ]
            }
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"role": "assistant", "content": json.dumps(output)}}],
                    "usage": {"total_tokens": 45},
                },
            )
        if request.url.path.endswith("/principal"):
            return httpx.Response(200, json={"tenantId": "one", "userId": "43"})
        if request.url.path.endswith("/authorize"):
            if self.expire and self.calls:
                return httpx.Response(401)
            return httpx.Response(200, json={"videoIds": [] if self.revoked else ["1001"]})
        assert request.url.path == "/internal/agent/feedback-snapshot"
        self.exports += 1
        body = json.loads(request.content)
        assert body["videoId"] == 1001
        assert set(body["sources"]) == {"COMMENT", "DANMAKU"}
        assert datetime.fromisoformat(body["end"]).tzinfo is None
        timestamp = datetime.now(UTC)
        unit = {
            "id": "C:7",
            "source": "COMMENT",
            "originalId": "7",
            "text": self.text,
            "author": False,
            "replyContext": "",
            "userId": "62",
            "createdAt": (timestamp - timedelta(minutes=3)).isoformat(),
        }
        counts = {
            "comments": "1",
            "danmaku": "0",
            "authorComments": "0",
            "authorDanmaku": "0",
            "uniqueAudience": "1",
        }
        data = (
            compact({"unit": unit})
            + b"\n"
            + compact({"receipt": {"counts": counts, "dataAsOf": timestamp.isoformat()}})
        )
        return httpx.Response(200, headers={"Content-Type": "application/x-ndjson"}, content=data)


LIVE = Settings(
    bridge_url="https://web.example",
    model_url="https://model.example/v1",
    model_token="model-token",
    model_name="example",
)


async def test_auth_resume_reuses_durable_snapshot_and_paid_response():
    bridge = Bridge()
    bridge.expire = True
    async with client(LIVE, bridge) as (http, svc):
        snap = await run(http, svc)
        assert snap["status"] == "WAITING_OPERATION"
        rid = snap["runId"]
        url = "/api/agent/runs/" + rid
        bridge.expire = False
        progress = (await http.get(url + "/analysis")).json()
        assert progress["phase"] == "WAITING_AUTH" and progress["charged_tokens"] == 45
        assert (await http.post(url + "/analysis/resume")).json() == {"status": "RESUMED", "job_id": rid}
        if worker := svc.inflight.get(rid):
            await worker
        resumed = (await http.get(url)).json()
        assert resumed["status"] == "SUCCEEDED" and resumed["modelCalls"] == 1
        assert (await http.get("/api/agent/traces/" + resumed["traceId"])).json()[0]["attributes"][
            "budgetTokens"
        ] == 45
        assert bridge.calls == bridge.exports == 1
        report = url + "/reports/" + (await http.get(url + "/artifacts")).json()[0]["id"]
        events = (
            await svc.store.get(
                (await svc.bridge.principal(http.headers["authorization"][7:])).owner, "runs", rid
            )
        )["events"]
        stages = [e["data"]["stage"] for e in events if e["type"] == "PROGRESS"]
        assert "feedback_analysis" in stages and stages.count("analysis_waiting_auth") == 1
        assert [e["data"]["url"] for e in events if e["type"] == "ARTIFACT_READY"] == [report]
        page = (await http.get(report)).text
        assert "<script>" not in page and "&lt;script&gt;" in page
        bridge.revoked = True
        assert (await http.get(report)).status_code == (await http.get(report + "/json")).status_code == 403


@pytest.mark.parametrize(
    "text,invalid,expected",
    [
        ("哈哈哈", False, "NO_FEEDBACK"),
        ("字幕" * 6000, False, "DIRECT_BUDGET_EXCEEDED"),
        ("字幕看不清", True, "INVALID_ANALYSIS"),
    ],
)
async def test_report_boundaries(monkeypatch, text, invalid, expected):
    monkeypatch.delenv("ECHO_FEEDBACK_EMBEDDING_URL", raising=False)
    bridge = Bridge(text, invalid_ref=invalid)
    async with client(LIVE, bridge) as (http, svc):
        snap = await run(http, svc)
        if expected == "INVALID_ANALYSIS":
            assert snap["status"] == "FAILED" and snap["errorCode"] == expected
            return
        assert bridge.calls == 0
        rid = snap["runId"]
        eid = snap["answer"]["evidenceIds"][0]
        fact = (await http.get(f"/api/agent/runs/{rid}/evidence/{eid}")).json()["feedback"]
        if expected == "NO_FEEDBACK":
            assert fact["status"] == expected and "url" not in fact
        else:
            assert fact["method"]["degraded_reason"] == expected


@pytest.mark.parametrize("fail", ["none", "rerank", "embedding"])
async def test_explicit_large_material_route(monkeypatch, fail):
    for key, value in {
        "EMBEDDING_URL": "https://external.example/v1/embeddings",
        "EMBEDDING_MODEL": "text-embedding",
        "EMBEDDING_API_KEY": "vector-secret",
        "EMBEDDING_REVISION": "v2",
        "EMBEDDING_DIMENSIONS": "2",
        "RERANK_URL": "https://external.example/v1/rerank",
        "RERANK_MODEL": "text-rerank",
        "RERANK_API_KEY": "rerank-secret",
    }.items():
        monkeypatch.setenv("ECHO_FEEDBACK_" + key, value)
    bridge = Bridge()
    requested = []

    def responder(request):
        if request.url.path.endswith("/feedback-snapshot"):
            model = bridge(request)
            u, r = map(json.loads, model.content.splitlines())
            units = [
                {
                    "unit": {
                        **u["unit"],
                        "id": f"C:{i}",
                        "originalId": str(i),
                        "text": str(i) + "字幕应该更大一点" * 600,
                    }
                }
                for i in range(7, 14)
            ]
            r["receipt"]["counts"]["comments"] = len(units)
            return httpx.Response(
                200,
                headers={"Content-Type": "application/x-ndjson"},
                content=b"\n".join(map(compact, [*units, r])),
            )
        if request.url.path.endswith("/embeddings"):
            requested.append("embedding")
            assert request.headers["authorization"] == "Bearer vector-secret"
            body = json.loads(request.content)
            assert all(len(t) <= 300 for t in body["input"])
            assert body["dimensions"] == 2 and body["encoding_format"] == "float"
            data = [
                {"index": i, "embedding": [0, 0] if fail == "embedding" else [3, 4]}
                for i in reversed(range(7))
            ]
            return httpx.Response(200, json={"model": "text-embedding", "data": data})
        if request.url.path.endswith("/rerank"):
            requested.append("rerank")
            assert request.headers["authorization"] == "Bearer rerank-secret"
            if fail == "rerank":
                return httpx.Response(503)
            docs = json.loads(request.content)["documents"]
            return httpx.Response(
                200, json={"results": [{"index": i, "relevance_score": i / 10} for i in range(len(docs))]}
            )
        if request.url.path.endswith("/chat/completions"):
            requested.append("topics")
            payload = json.loads(json.loads(request.content)["messages"][1]["content"])
            assert [d["id"] for d in payload] == (
                ["C:7", "C:8", "C:9", "C:10", "C:11"]
                if fail == "rerank"
                else ["C:7", "C:13", "C:12", "C:11", "C:10"]
            )
        return bridge(request)

    async with client(LIVE, responder) as (http, svc):
        snap = await run(http, svc)
        assert snap["status"] == "SUCCEEDED"
        rid = snap["runId"]
        eid = snap["answer"]["evidenceIds"][0]
        facts = (await http.get(f"/api/agent/runs/{rid}/evidence/{eid}")).json()["feedback"]
        method = facts["method"]
        if fail == "embedding":
            assert requested == ["embedding"]
            assert (
                method["analysis_mode"] == "KEYWORDS" and method["degraded_reason"] == "EMBEDDING_UNAVAILABLE"
            )
        else:
            assert requested == ["embedding", "rerank", "topics"]
            assert method["analysis_mode"] == "REPRESENTATIVE_LLM"
            assert method["selection"]["rerank_degraded"] is (fail == "rerank")
            assert method["selection"]["representatives"] == 5
            assert method["confirmed_records"] == 1 and method["eligible"] == 7
        assert "secret" not in str(facts)


@pytest.mark.parametrize("mode", ["reauth", "tamper", "cancel", "revoked", "policy"])
async def test_handoff_recovery(tmp_path, monkeypatch, mode):
    """Lose the worker after the paid result commits, before publish."""
    from dataclasses import replace

    cfg = replace(LIVE, database="sqlite+aiosqlite:///" + str(tmp_path / "pending.db"))
    bridge = Bridge()
    async with client(cfg, bridge) as (http, svc):

        async def lose_worker(*args):
            return None

        monkeypatch.setattr(svc.ledger, "deliver", lose_worker)
        snap = await run(http, svc)
        assert snap["status"] == "WAITING_OPERATION"
        rid = snap["runId"]
        p = await svc.bridge.principal("demo")
        url = "/api/agent/runs/" + rid
        assert (await http.get(url + "/artifacts")).json() == []
        pending = await svc.store.get(p.owner, "pending_delivery", rid)
        assert pending["tokens"] == 45
        assert bridge.calls == bridge.exports == 1
        if mode == "tamper":
            pending["outcome"]["text"] = "incorrect"
            await svc.store.put(p.owner, "pending_delivery", rid, pending)
        if mode == "policy":
            cfg = replace(cfg, share_preferences=True)
    async with client(cfg, bridge) as (http, svc):
        if mode == "policy":
            assert (await http.get(url)).json()["errorCode"] == "EXECUTION_POLICY_CHANGED"
        else:
            assert (await http.get(url + "/analysis")).json()["phase"] == "WAITING_AUTH"
            bridge.revoked = mode == "revoked"
            if mode == "revoked":
                assert (await http.post(url + "/analysis/resume")).status_code == 403
            if mode in {"revoked", "cancel"}:
                await http.post(url + "/cancel")
                assert (await http.get(url)).json()["status"] == "CANCELLED"
            else:
                assert (await http.post(url + "/analysis/resume")).status_code == 200
                if task := svc.inflight.get(rid):
                    await task
                result = (await http.get(url)).json()
                if mode == "tamper":
                    assert result["errorCode"] == "INVALID_OPERATION_STATE"
                else:
                    assert result["status"] == "SUCCEEDED" and result["modelCalls"] == 1
                    assert result["answer"]["text"] == pending["outcome"]["text"]
                    assert (await http.get(url + "/analysis")).json()["phase"] == "READY"
                    spans = (await http.get("/api/agent/traces/" + result["traceId"])).json()
                    assert spans[0]["attributes"]["budgetTokens"] == 45
                    assert sum(s["name"] == "agent.model" for s in spans) == 1
        row = await svc.store.get(p.owner, "runs", rid)
        assert not await svc.store.get(p.owner, "pending_delivery", rid)
        assert bridge.calls == bridge.exports == 1
        assert sum(e["type"] == "DONE" for e in row["events"]) == 1
        assert sum(e["type"] == "ARTIFACT_READY" for e in row["events"]) == int(mode == "reauth")
