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


if __name__ == "__main__":
    main()
