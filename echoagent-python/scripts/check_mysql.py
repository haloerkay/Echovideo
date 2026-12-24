"""Integration check. Only run against a disposable, *empty* MySQL test schema."""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service


async def validate(url):
    database = make_url(url)
    if database.drivername != "mysql+asyncmy" or not (database.database or "").startswith("echo_test_"):
        raise ValueError("Provide ECHO_CHECK_DATABASE for a new echo_test_* schema")
    engine = create_async_engine(database)
    try:
        async with engine.connect() as conn:
            if (await conn.execute(text("SHOW TABLES"))).first():
                raise ValueError("Requires an empty database")
            print("MySQL", await conn.scalar(text("SELECT VERSION()")))
    finally:
        await engine.dispose()


async def restore_model_result(url):
    """Exercise the real JSON column, writer lease and a fresh application instance."""
    calls = []

    async def answer(request):
        calls.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "你好，欢迎回来。"}}],
                "usage": {"total_tokens": 29},
            },
        )

    async def interrupted(*_):
        raise asyncio.CancelledError

    settings = Settings(
        database=url,
        model_url="https://provider.invalid",
        model_name="synthetic",
        model_token="local-fixture",
    )
    svc = Service(settings, httpx.MockTransport(answer))
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        svc.ledger.deliver = interrupted
        snap = await svc.create(p, {"message": "你好"}, "mysql.resume")
        rid = snap["runId"]
        (result,) = await asyncio.gather(svc.inflight[rid], return_exceptions=True)
        assert isinstance(result, asyncio.CancelledError)
        assert await svc.store.get(p.owner, "graph_checkpoints", rid)
    finally:
        await svc.close()
    svc = Service(settings, httpx.MockTransport(answer))
    await svc.start()
    try:
        await asyncio.gather(*list(svc.inflight.values()))
        row = await svc.record(p, rid)
        assert row["snapshot"]["status"] == "SUCCEEDED", row["snapshot"]["errorCode"]
        assert row["snapshot"]["answer"]["text"] == "你好，欢迎回来。"
        assert row["usage"] == 29 and len(calls) == len(row["observations"]) == 1
        assert [x["type"] for x in row["events"]].count("DONE") == 1
        assert not await svc.store.get(p.owner, "graph_checkpoints", rid)
        await svc.ledger.delete_session(p.owner, snap["sessionId"])
    finally:
        await svc.close()
    print("MySQL LangGraph recovery passed with one synthetic model dispatch and one terminal event.")


def check_memory(settings):
    """A correction transfers ownership of the learned entry to its latest source session."""
    headers = {"Authorization": "Bearer demo-bob"}
    memories = "/api/agent/memories"

    def declare(client, message, decision):
        run = client.post("/api/agent/runs", json={"message": message}).raise_for_status()
        path = run.headers["location"]
        assert client.get(path + "/events").raise_for_status().text.count("event:DONE") == 1
        snapshot = client.get(path).raise_for_status().json()
        assert snapshot["status"] == "SUCCEEDED" and snapshot["totalModelCalls"] == 0
        [job] = client.get(path + "/memory-jobs").raise_for_status().json()
        assert job["state"] == "SUCCEEDED" and job["decision_counts"] == {decision: 1}
        return "/api/agent/sessions/" + snapshot["sessionId"]

    with TestClient(build_app(settings), headers=headers) as client:
        original = declare(client, "记一下，我在天津大学", "ADD")
        [first] = client.get(memories).raise_for_status().json()["items"]
        assert first["version"] == 1 and first["content"]["text"] == "我在天津大学"
        correction = declare(client, "请记住，我现在转到南开大学了", "SUPERSEDE_AUTO")
        assert correction != original
        manual = dict(kind="PROFILE", text="手工录入的资料", scope=dict(type="USER", key="self"))
        receipt = (
            client.post(
                memories,
                json=dict(expectedVersion=0, content=manual),
                headers={"Idempotency-Key": "test.mysql.manual"},
            )
            .raise_for_status()
            .json()
        )
    with TestClient(build_app(settings), headers=headers) as client:
        client.delete(original).raise_for_status()
        learned = memories + "/" + first["id"]
        current = client.get(learned).raise_for_status().json()
        assert current["version"] == 2 and current["content"]["text"] == "我现在转到南开大学了"
        client.delete(correction).raise_for_status()
        assert client.get(learned).status_code == 404
        [remaining] = client.get(memories).raise_for_status().json()["items"]
        assert remaining["id"] == receipt["id"] and remaining["content"]["text"] == manual["text"]
    print("MySQL memory revision, restart, source deletion and manual entry retention passed.")


def main():
    url = os.environ["ECHO_CHECK_DATABASE"]
    for key in list(os.environ):
        if key.startswith("ECHO_"):
            del os.environ[key]
    asyncio.run(validate(url))
    asyncio.run(restore_model_result(url))
    settings = Settings(database=url)
    headers = {"Authorization": "Bearer demo-alice"}
    with TestClient(build_app(settings), headers=headers) as client:
        try:
            with TestClient(build_app(settings)):
                raise AssertionError("Second writer started")
        except AgentError as exc:
            assert exc.code == "STORAGE_FENCED"

        def submit(_):
            request = client.post(
                "/api/agent/runs",
                json={"message": "给视频1001做一份观众反馈报告"},
                headers={"Idempotency-Key": "test.mysql.1"},
            )
            assert request.status_code == 202, request.text
            return request.headers["location"]

        with ThreadPoolExecutor(max_workers=6) as pool:
            paths = set(pool.map(submit, range(12)))
        assert len(paths) == 1
        path = paths.pop()
        events = client.get(path + "/events").raise_for_status().text
        assert events.count("event:DONE") == 1
        snap = client.get(path).json()
        assert snap["status"] == "SUCCEEDED", snap
        artifact = client.get(path + "/artifacts").json()[0]["id"]
        report = path + "/reports/" + artifact + "/json"
        data = client.get(report).raise_for_status().json()
        assert data["originalSearchPool"]
    with TestClient(build_app(settings), headers=headers) as client:
        assert submit(0) == path
        assert client.get(path).json() == snap
        assert client.get(report).json() == data
        assert client.get(report, headers={"Authorization": "Bearer demo-bob"}).status_code == 404
        assert client.get(path + "/events").text == events
        messages = (
            client.get("/api/agent/sessions/" + snap["sessionId"] + "/messages").raise_for_status().json()
        )
        assert len(messages) == 2
        assert client.delete("/api/agent/sessions/" + snap["sessionId"]).status_code == 202
        assert client.get(report).status_code == 404
    print(
        "Writer exclusion, 12 idempotent requests, events, restart, history, isolation and deletion passed."
    )
    check_memory(settings)


if __name__ == "__main__":
    main()
