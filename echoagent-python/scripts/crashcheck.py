"""Kill a disposable agent worker at a known boundary, then reopen its SQLite database."""

import asyncio
import json
import multiprocessing
import os
import signal
import sqlite3
import tempfile
import threading
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from echoagent import native_plan, query
from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.ledger import Ledger
from echoagent.store import Store

API = "/api/agent"
MESSAGE = {"message": "帮我筛选作品"}
READ = {"message": "这条视频昨天有多少条弹幕？", "context": {"videoId": "1001"}}
ANSWER = "这是本地模型返回的唯一结果。"
AUTH = {"Authorization": "Bearer demo"}
MODEL = "https://model.invalid/v1"
TOKEN = "crashcheck-synthetic-model-token"
CASES = ("in_flight", "before_delivery", "read_checkpoint", "cancelled", "deleted")


def settings(root):
    return Settings(
        database="sqlite+aiosqlite:///" + str(root / "run.db"),
        model_url=MODEL,
        model_name="synthetic",
        model_token=TOKEN,
    )


def client(root, hold_request=None):
    async def provider(request):
        # The separate log survives the kill and also counts any retries on recovery.
        with (root / "dispatches").open("a") as log:
            log.write(f"{request.method} {request.url}\n")
        if hold_request:
            await hold_request()
        message = {"role": "assistant", "content": ANSWER}
        return httpx.Response(200, json={"choices": [{"message": message}], "usage": {"total_tokens": 50}})

    return TestClient(build_app(settings(root), httpx.MockTransport(provider)), headers=AUTH)


def submit(web, boundary):
    body = READ if boundary == "read_checkpoint" else MESSAGE
    response = web.post(API + "/runs", json=body, headers={"Idempotency-Key": "crashcheck"})
    assert response.status_code == 202, response.text
    return response.headers["Location"]


def worker(root, boundary, report):
    # Only the process about to die gets a hook. No production stop/cancel path runs.
    reached = threading.Event()

    async def suspend(*args, **kwargs):
        reached.set()
        await asyncio.Event().wait()

    if boundary == "read_checkpoint":
        query.execute = suspend
    elif boundary != "in_flight":
        Ledger.deliver = suspend
    with client(root, suspend if boundary == "in_flight" else None) as web:
        path = submit(web, boundary)
        assert reached.wait(10), web.get(path).text
        snap = web.get(path).raise_for_status().json()
        assert snap["status"] == "RUNNING"
        if boundary == "cancelled":
            assert web.post(path + "/cancel").raise_for_status().json()["status"] == "CANCELLED"
        elif boundary == "deleted":
            assert web.delete(f"{API}/sessions/{snap['sessionId']}").status_code == 202
        report.send(path)
        threading.Event().wait(30)
        raise TimeoutError("The parent did not kill the worker")


async def check_fence(root):
    other = Store(settings(root).database)
    try:
        await other.start()
    except AgentError as exc:
        assert exc.code == "STORAGE_FENCED", exc.code
    else:
        await other.close()
        raise AssertionError("A second process acquired the writer lock")


def kill_worker(root, boundary):
    ctx = multiprocessing.get_context("spawn")
    receive, report = ctx.Pipe(duplex=False)
    child = ctx.Process(target=worker, args=(root, boundary, report))
    child.start()
    report.close()
    try:
        assert receive.poll(20), "Worker failed to reach the injection point"
        path = receive.recv()
        asyncio.run(check_fence(root))
        assert child.is_alive()
        child.kill()
        child.join(5)
        if os.name == "posix":
            assert child.exitcode == -signal.SIGKILL, child.exitcode
        else:
            assert child.exitcode not in (None, 0), child.exitcode
        return path
    finally:
        receive.close()
        if child.is_alive():
            child.kill()
            child.join(5)
        child.close()


def inspect_run(root, path, *, active=False, deleted=False):
    # Read committed data after the process has exited and before Service.start can repair it.
    with closing(sqlite3.connect((root / "run.db").as_uri() + "?mode=ro", uri=True)) as db:
        assert not db.execute("SELECT 1 FROM echo_documents_v1 WHERE instr(body, ?)", (TOKEN,)).fetchone()
        if deleted:
            rid = path.rsplit("/", 1)[1]
            leftovers = db.execute(
                "SELECT namespace FROM echo_documents_v1 WHERE instr(name, ?) OR instr(body, ?)", (rid, rid)
            ).fetchall()
            assert not leftovers, leftovers
            return
        rows = db.execute("SELECT owner, body FROM echo_documents_v1 WHERE namespace='runs'").fetchall()
        assert len(rows) == 1
        owner, body = rows[0]
        row = json.loads(body)
        rid = row["snapshot"]["runId"]
        assert path == API + "/runs/" + rid
        index = db.execute("SELECT name FROM echo_documents_v1 WHERE namespace='active'").fetchall()
        assert index == ([(rid,)] if active else [])
        checkpoints = db.execute(
            "SELECT owner, name FROM echo_documents_v1 WHERE namespace='graph_checkpoints'"
        ).fetchall()
        if active and row.get("graphHash"):
            assert checkpoints == [(owner, rid)]
        else:
            assert not checkpoints and not row.get("graphHash")
        return row


def replay(web, path, cursor=0):
    resp = web.get(path + "/events", headers={"Last-Event-ID": str(cursor)}).raise_for_status()
    return [json.loads(line[5:]) for line in resp.iter_lines() if line.startswith("data:")]


def recover(root, path, boundary):
    with client(root) as web:
        if boundary == "deleted":
            assert web.get(path).status_code == web.get(path + "/events").status_code == 404
            return
        events = replay(web, path)
        snap = web.get(path).raise_for_status().json()
        assert submit(web, boundary) == path
        assert web.get(path, headers={"Authorization": "Bearer other"}).status_code == 404
        assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
        types = [e["type"] for e in events]
        assert types.count("DONE") == 1 and types[-1] == "DONE"
        assert events[-1]["data"]["status"] == snap["status"]
        assert events[-1]["data"]["run_id"] == snap["runId"]
        assert replay(web, path, len(events) - 1) == events[-1:]
        assert replay(web, path, len(events)) == []
        calls = 0 if boundary == "read_checkpoint" else 1
        assert snap["totalModelCalls"] == snap["modelCalls"] == calls, snap
        history = web.get(f"{API}/sessions/{snap['sessionId']}/messages").raise_for_status().json()
        if boundary in {"before_delivery", "read_checkpoint"}:
            assert snap["status"] == "SUCCEEDED", snap
            assert types.count("ANSWER") == 1 and "ERROR" not in types
            assert [m["role"] for m in history] == ["USER", "ASSISTANT"]
            assert history[-1]["text"] == snap["answer"]["text"]
            if boundary == "read_checkpoint":
                (eid,) = snap["answer"]["evidenceIds"]
                data = web.get(path + "/evidence/" + eid).raise_for_status().json()["data"]
                assert (data["videoId"], data["metric"], data["value"]) == (1001, "bullet_count", 128)
                created = datetime.fromisoformat(snap["createdAt"]).astimezone(SHANGHAI)
                assert data["date"] == (created.date() - timedelta(days=1)).isoformat()
            else:
                assert history[-1]["text"] == ANSWER
        else:
            if boundary == "cancelled":
                assert snap["status"] == "CANCELLED" and snap["stopReason"] == "USER_CANCELLED", snap
                assert types.count("ABORT") == 1 and "ERROR" not in types
            else:
                assert snap["status"] == "FAILED" and snap["errorCode"] == "RUNNER_LOST", snap
                assert types.count("ERROR") == 1 and "ABORT" not in types
            assert "ANSWER" not in types
            assert snap["answer"] is None and [m["role"] for m in history] == ["USER"]
        return snap, events, history


def check_interruption(root, path, boundary):
    if boundary == "deleted":
        inspect_run(root, path, deleted=True)
    elif boundary == "cancelled":
        row = inspect_run(root, path)
        assert row["snapshot"]["status"] == "CANCELLED" and row["usage"] == 50
        return row["usage"]
    else:
        row = inspect_run(root, path, active=True)
        assert row["snapshot"]["status"] == "RUNNING" and row["snapshot"]["answer"] is None
        assert all(e["type"] not in {"DONE", "ANSWER"} for e in row["events"])
        if boundary == "read_checkpoint":
            assert row.get("graphHash") and not row.get("liveMeter")
            return 0
        meter = row["liveMeter"]
        assert meter["calls"] == len(meter["observations"]) == 1
        if boundary == "before_delivery":
            assert row.get("graphHash"), "Missing decision checkpoint"
            assert meter["tokens"] == 50 and meter["observations"][0]["result"] == "OK"
        else:
            assert meter["tokens"] > 0 and "end" not in meter["observations"][0]
        return meter["tokens"]


def check(boundary):
    assert boundary in CASES
    with tempfile.TemporaryDirectory(prefix="echo-crash-") as directory:
        root = Path(directory).resolve()
        log = root / "dispatches"
        log.touch()
        path = kill_worker(root, boundary)
        tokens = check_interruption(root, path, boundary)
        # A fresh execution would revisit workflow.prepare() and choose a plan again.
        with patch.object(native_plan, "freeze", wraps=native_plan.freeze) as plan:
            first = recover(root, path, boundary)
            assert first == recover(root, path, boundary), "Reopening the database changed a terminal run"
            plan.assert_not_called()
        calls = 0 if boundary == "read_checkpoint" else 1
        assert log.read_text().splitlines() == [f"POST {MODEL}/chat/completions"] * calls
        if boundary == "deleted":
            inspect_run(root, path, deleted=True)
            print("deleted: 404, 1 dispatch, no remaining run reference")
            return
        saved = inspect_run(root, path)
        assert saved["usage"] == tokens and len(saved.get("observations", [])) == calls
        if calls:
            expected = "UNKNOWN" if boundary == "in_flight" else "REPORTED"
            assert saved["observations"][0]["state"] == expected
        snap = first[0]
        reason = snap["errorCode"] or snap["stopReason"]
        print(f"{boundary}: {snap['status']} ({reason}), dispatches={calls}, DONE=1")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O so the checks are enabled")
    for name in list(os.environ):
        if name.startswith(("ECHO_", "LANGCHAIN_", "LANGSMITH_")):
            del os.environ[name]
    for point in CASES:
        check(point)
