"""Integration check. Only run against a disposable, *empty* MySQL test schema."""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError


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


def main():
    url = os.environ["ECHO_CHECK_DATABASE"]
    for key in list(os.environ):
        if key.startswith("ECHO_"):
            del os.environ[key]
    asyncio.run(validate(url))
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
