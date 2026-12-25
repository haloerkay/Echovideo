import asyncio
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from echoagent import query
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError, Outcome
from echoagent.service import Service
from echoagent.store import Store

API = "/api/agent"
AUTH = {"Authorization": "Bearer demo"}
OTHER = {"Authorization": "Bearer other"}


@pytest.fixture
def web():
    with TestClient(build_app(Settings()), headers=AUTH) as client:
        yield client


def submit(web, text, *, sid=None, vid=None, reply=None, key=None):
    body = {"message": text, "sessionId": sid, "replyToRunId": reply}
    if vid:
        body["context"] = {"videoId": vid}
    resp = web.post(API + "/runs", json=body, headers={"Idempotency-Key": key} if key else {})
    assert resp.status_code == 202, resp.text
    assert resp.headers["Location"] == API + "/runs/" + resp.json()["runId"]
    return resp.headers["Location"]


def done(web, url):
    response = web.get(url + "/events")
    assert response.status_code == 200, response.text
    events = [json.loads(x[5:]) for x in response.text.splitlines() if x.startswith("data:")]
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert [e["type"] for e in events].count("DONE") == 1 and events[-1]["type"] == "DONE"
    snap = web.get(url).json()
    assert events[-1]["data"]["status"] == snap["status"]
    return snap


def fact(web, url, snap):
    return web.get(url + "/evidence/" + snap["answer"]["evidenceIds"][0]).json()


def test_endpoints():
    def normalize(s):
        return re.sub(r"\{[^}]+\}", "{}", s)

    root = Path(__file__).resolve().parents[2]
    table = (root / "docs/echoagent-python/01-contracts.md").read_text(encoding="utf-8")
    old = re.findall(r"^\| (GET|POST|DELETE|PUT|PATCH) \| `([^`]+)`", table, re.M)
    expected = {(method, normalize(API + path)) for method, path in old[:49]}
    actual = {
        (method.upper(), normalize(path))
        for path, info in build_app().openapi()["paths"].items()
        if path.startswith(API + "/")
        for method in info
    }
    assert len(expected) == 49 and actual == expected


def test_turns_replay_isolation_and_date(web):
    url = submit(web, "这条视频昨天有多少条弹幕？", vid="1001", key="retry")
    first = done(web, url)
    sid = first["sessionId"]
    assert first["status"] == "SUCCEEDED"
    assert url == submit(web, "这条视频昨天有多少条弹幕？", vid="1001", key="retry")
    assert (
        web.post(API + "/runs", json={"message": "other"}, headers={"Idempotency-Key": "retry"}).status_code
        == 409
    )
    assert web.get(url, headers=OTHER).status_code == 404
    x = fact(web, url, first)
    assert x["data"]["value"] == 128
    assert web.get(url + "/evidence/" + x["id"], headers=OTHER).status_code == 404
    replay = web.get(url + "/events", headers={"Last-Event-ID": "2"}).text
    assert replay.startswith("id:3") and replay.count("event:DONE") == 1
    assert web.get(url + "/events", headers={"Last-Event-ID": "99999"}).status_code == 400
    url2 = submit(web, "刚才查的是哪条视频，一共多少条", sid=sid)
    second = done(web, url2)
    y = fact(web, url2, second)
    assert y["data"] == x["data"] and y["id"] != x["id"]
    assert second["steps"] == 0
    url3 = submit(web, "那前天呢", sid=sid)
    third = done(web, url3)
    z = fact(web, url3, third)
    assert z["data"]["date"] != x["data"]["date"] and z["data"]["value"] == 128
    assert third["steps"] == 1
    assert done(web, submit(web, "那今天呢", sid=sid))["status"] == "NEEDS_INPUT"
    history = web.get(f"{API}/sessions/{sid}/messages").json()
    assert [m["role"] for m in history] == ["USER", "ASSISTANT"] * 4
    assert web.delete(f"{API}/sessions/{sid}").status_code == 202
    assert web.get(url).status_code == 404


def test_one_reply_and_forbidden(web):
    q = done(web, submit(web, "昨天有多少条弹幕"))
    assert q["status"] == "NEEDS_INPUT"
    a = done(web, submit(web, "1001", sid=q["sessionId"], reply=q["runId"]))
    assert a["status"] == "SUCCEEDED" and a["turnSeq"] == 2
    assert (
        web.post(
            API + "/runs", json=dict(message="1001", sessionId=q["sessionId"], replyToRunId=q["runId"])
        ).status_code
        == 409
    )
    no = done(web, submit(web, "视频2001昨天有多少条弹幕"))
    assert no["status"] == "FAILED" and no["errorCode"] == "FORBIDDEN" and not no["answer"]


def test_report_and_draft(web):
    url = submit(web, "请分析评论和弹幕，给出观众反馈报告", vid="1001")
    run = done(web, url)
    assert run["status"] == "SUCCEEDED", run
    assert web.get(url + "/analysis").json()["phase"] == "READY"
    docs = web.get(url + "/artifacts").json()
    assert docs and "content" not in docs[0]
    link = url + "/reports/" + docs[0]["id"]
    assert web.get(link).headers["content-type"].startswith("text/html")
    assert web.get(link + "/json").json()["originalSearchPool"]
    assert web.get(link, headers=OTHER).status_code == 404
    draft = submit(web, "给视频1001生成评论草稿")
    assert done(web, draft)["status"] == "SUCCEEDED"
    path = draft + "/creator-draft"
    data = web.get(path).json()
    assert data["state"] == "DRAFT"
    batch = {"items": data["items"]}
    assert web.post(path + "/confirm", json=batch).json()["state"] == "PUBLISHED"
    assert web.post(path + "/confirm", json=batch).json()["state"] == "PUBLISHED"
    batch["items"][0]["text"] = "换个写法"
    assert web.post(path + "/confirm", json=batch).status_code == 409


def test_trace_and_bad_input(web):
    for message in (" ", "x" * 2001):
        assert web.post(API + "/runs", json={"message": message}).status_code == 400
    assert (
        web.post(
            API + "/runs", json={"message": "hello"}, headers={"Authorization": "Bearer invalid"}
        ).status_code
        == 401
    )
    url = submit(web, "你能做什么")
    snap = done(web, url)
    assert snap["route"] == "FAQ"
    trace = API + "/traces/" + snap["traceId"]
    assert web.get(trace, headers=OTHER).status_code == 404
    span = web.get(trace).json()[0]
    payload = span["payload"]
    details = url + f"/trace-payloads/{span['spanId']}/output/{payload['bytes']}/{payload['sha']}"
    assert web.get(details).status_code == 200 and web.get(details + "a").status_code == 404


@pytest.mark.parametrize("cancel", [True, False])
async def test_concurrency_and_finalization(monkeypatch, cancel):
    svc = Service(Settings())
    await svc.start()
    busy = asyncio.Event()
    release = asyncio.Event()

    async def slow(svc, task):
        busy.set()
        await release.wait()
        return Outcome("ok")

    monkeypatch.setattr(query, "execute", slow)
    try:
        p = await svc.bridge.principal("demo")
        runs = await asyncio.gather(*(svc.create(p, {"message": "你能做什么"}, "dup") for _ in range(10)))
        assert len({s["runId"] for s in runs}) == 1
        rid = runs[0]["runId"]
        await asyncio.wait_for(busy.wait(), 3)
        worker = svc.inflight[rid]
        if cancel:
            await svc.ledger.stop(p.owner, rid, cancel=True)
        else:
            await svc.create(p, dict(message="你能做什么", sessionId=runs[0]["sessionId"]), None)
        release.set()
        await worker
        row = await svc.record(p, rid)
        assert row["snapshot"]["stopReason"] == ("USER_CANCELLED" if cancel else "SUPERSEDED")
        assert [x["type"] for x in row["events"]][-2:] == ["ABORT", "DONE"]
        assert row["snapshot"]["answer"] is None
    finally:
        release.set()
        await svc.close()


async def test_restart_and_fencing(tmp_path):
    conf = Settings(database="sqlite+aiosqlite:///" + str(tmp_path / "test.db"))
    svc = Service(conf)
    await svc.start()
    p = await svc.bridge.principal("demo")
    other = Store(conf.database)
    with pytest.raises(AgentError, match="STORAGE_FENCED"):
        await other.start()
    ids = []
    for i in range(3):
        row, _ = await svc.ledger.admit(
            p, {"message": "视频1001昨天有多少条弹幕" if i < 2 else "视频1001观众反馈报告"}, None
        )
        ids.append(row["snapshot"]["runId"])
        if i:
            await svc.ledger.transition(p.owner, ids[-1], "QUEUED", "RUNNING")
    await svc.ledger.transition(p.owner, ids[-1], "RUNNING", "WAITING_OPERATION")
    await svc.close()
    new = Service(conf)
    try:
        await new.start()
        await asyncio.gather(*list(new.inflight.values()))
        assert (await new.owned(p, ids[0]))["status"] == "SUCCEEDED"
        assert (await new.owned(p, ids[1]))["errorCode"] == "RUNNER_LOST"
        assert (await new.owned(p, ids[2]))["status"] == "SUCCEEDED"
    finally:
        await new.close()


async def test_driver_cancellation_does_not_lose_other_runs():
    from sqlalchemy import text

    store = Store("sqlite+aiosqlite:///:memory:")
    await store.start()
    try:
        await store.put("o", "runs", "kept", {"state": 1})
        async with asyncio.timeout(3):
            with pytest.raises(TimeoutError):
                async with store.transaction() as tx:
                    await tx.put("o", "runs", "rolledback", {"state": 2})
                    async with asyncio.timeout(0.002):
                        await tx.execute(
                            text(
                                "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<200000) SELECT sum(x) FROM n"
                            )
                        )
        assert await store.get("o", "runs", "kept") == {"state": 1}
        assert await store.get("o", "runs", "rolledback") is None
    finally:
        await store.close()


async def test_crash_between_pause_and_handoff(tmp_path):
    from datetime import UTC, datetime, timedelta

    conf = Settings(database="sqlite+aiosqlite:///" + str(tmp_path / "handoff.db"))
    svc = Service(conf)
    await svc.start()
    p = await svc.bridge.principal("demo")
    row, _ = await svc.ledger.admit(p, {"message": "视频1001观众反馈报告"}, None)
    rid = row["snapshot"]["runId"]
    await svc.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
    await svc.ledger.transition(p.owner, rid, "RUNNING", "WAITING_OPERATION")
    await svc.store.put(
        p.owner,
        "feedback_jobs",
        rid,
        {
            "job_id": rid,
            "phase": "WAITING_AUTH",
            "deadline": (datetime.now(UTC) + timedelta(minutes=1)).isoformat(),
        },
    )
    await svc.close()
    other = Service(conf)
    try:
        await other.start()
        assert not other.inflight
        assert (await other.record(p, rid))["phase"] == "waiting_auth"
    finally:
        await other.close()


async def test_demo_and_real_cannot_share_a_store(tmp_path):
    url = "sqlite+aiosqlite:///" + str(tmp_path / "bound.db")
    first = Service(Settings(database=url))
    await first.start()
    await first.close()
    other = Service(Settings(database=url, bridge_url="https://website.invalid"))
    with pytest.raises(AgentError, match="STORAGE_PROFILE_MISMATCH"):
        await other.start()
    await other.close()


def test_empty_bridge_cannot_switch_business_to_demo(monkeypatch):
    monkeypatch.setenv("ECHO_MODE", "business")
    monkeypatch.setenv("ECHO_BRIDGE_URL", "/")
    with pytest.raises(ValueError):
        Settings.env()


def test_history_authorizes_only_turns_in_requested_page(web, monkeypatch):
    first = done(web, submit(web, "查视频1001昨天的弹幕数"))
    sid = first["sessionId"]
    second = done(web, submit(web, "查视频1002前天的弹幕数", sid=sid))
    assert first["status"] == second["status"] == "SUCCEEDED"
    path = f"{API}/sessions/{sid}/messages"
    page = web.get(path, params={"before": 3}).raise_for_status().json()
    assert [item["sequence"] for item in page] == [1, 2]
    bridge = web.app.state.service.bridge
    require = bridge.require

    async def revoked(principal, video_id, **kwargs):
        if str(video_id) == "1002":
            raise AgentError("FORBIDDEN", 403)
        await require(principal, video_id, **kwargs)

    monkeypatch.setattr(bridge, "require", revoked)
    assert web.get(path, params={"before": 3}).raise_for_status().json() == page
    assert web.get(path, params={"before": 2}).json() == page[:1]
    assert web.get(path, params={"before": 1}).json() == []
    assert web.get(path, params={"before": 4}).status_code == 403
    assert web.get(path).status_code == 403
    assert web.get(path, params={"before": 3}, headers=OTHER).status_code == 404
