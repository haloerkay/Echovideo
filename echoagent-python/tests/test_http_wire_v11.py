"""Byte-level HTTP probes that complement the 49-route dispatch matrix."""

import hashlib
import json
from datetime import datetime

import httpx
import pytest

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.memory import job_view
from echoagent.sse_hub import RunEvents

BASE = "/api/agent"


def test_openapi_describes_actual_error_and_download_types():
    routes = build_app(Settings()).openapi()["paths"]
    for path, methods in routes.items():
        for method in methods.values():
            responses = method["responses"]
            assert "422" not in responses
            for code in ("400", "4XX"):
                content = responses[code]["content"]
                assert set(content) == {"application/json"}
                assert content["application/json"]["schema"]["$ref"].endswith("/ErrorResponse")
        if path.endswith("/events"):
            stream = methods["get"]["responses"]["200"]
            assert set(stream["content"]) == {"text/event-stream"}
            assert "X-Accel-Buffering" in stream["headers"]
        if path.endswith("/reports/{artifact_id}"):
            assert set(methods["get"]["responses"]["200"]["content"]) == {"text/html"}
    assert set(routes[BASE + "/runs"]["post"]["responses"]["202"]["headers"]) == {"Location", "X-Trace-ID"}


@pytest.fixture
async def site(request, tmp_path, monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    settings = Settings(artifact_dir=str(tmp_path) if getattr(request, "param", False) else "")
    app = build_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://test",
            transport=httpx.ASGITransport(app=app),
            headers={"Authorization": "Bearer demo"},
        ) as http,
    ):
        svc = app.state.service
        user = await svc.bridge.principal("demo")
        yield http, svc, user
        assert not svc.sse._listeners and svc.streams._value == 64


async def submit(http, message="视频1001昨天有多少条弹幕"):
    reply = await http.post(BASE + "/runs", json={"message": message})
    assert reply.status_code == 202
    snap = reply.json()
    url = BASE + "/runs/" + snap["runId"]
    assert reply.headers["location"] == url
    assert reply.headers["x-trace-id"] == snap["traceId"]
    return url, snap


def invalid(reply, code="INVALID_REQUEST"):
    assert reply.status_code == 400
    assert reply.headers["cache-control"] == "no-store"
    assert set(reply.json()) == {"code", "message"}
    assert reply.json()["code"] == code
    assert reply.json()["message"] and reply.json()["message"] != code


async def test_event_replay_exact_bytes_and_invalid_cursors(site, monkeypatch):
    http, svc, user = site
    url, snap = await submit(http)
    rid = snap["runId"]
    stream = url + "/events"
    first = (await http.get(stream)).raise_for_status()
    assert first.headers["content-type"].split(";")[0] == "text/event-stream"
    assert first.headers["x-accel-buffering"] == "no"
    assert first.headers["cache-control"] == "no-store"
    row = await svc.store.get(user.owner, "runs", rid)
    frames = []
    for seq, event in enumerate(row["events"], 1):
        assert event["sequence"] == seq
        dto = {k: event[k] for k in ("sequence", "type", "data", "at")}
        payload = json.dumps(dto, separators=(",", ":"), ensure_ascii=False)
        frames.append(f"id:{seq}\nevent:{event['type']}\ndata:{payload}\n\n".encode())
    assert len(frames) > 1 and first.content == b"".join(frames)
    assert first.content.count(b"\nevent:DONE\n") == 1
    assert b"\nevent:DONE\n" in frames[-1]

    # Simulate a backend which reorders keys or adds an internal column.
    async def reordered(p, run_id):
        assert p.owner == user.owner and str(run_id) == rid
        return {**row, "events": [dict(reversed(e.items()), private=True) for e in row["events"]]}

    monkeypatch.setattr(svc, "record", reordered)
    for value, start in [("", 0), ("0", 0), ("+01", 1), (str(len(frames)), len(frames))]:
        reply = await http.get(stream, headers={"Last-Event-ID": value})
        assert reply.status_code == 200 and reply.content == b"".join(frames[start:])
    for value in ["-1", str(len(frames) + 1), str(2**63 - 1), str(-(2**63))]:
        invalid(await http.get(stream, headers={"Last-Event-ID": value}), "INVALID_CURSOR")
    for value in ["?", "1.0", "0_1", "0,1", str(2**63), str(-(2**63) - 1)]:
        invalid(await http.get(stream, headers={"Last-Event-ID": value}))
    invalid(await http.get(stream, headers=[("Last-Event-ID", "0"), ("Last-Event-ID", "1")]))


async def test_message_cursor_and_page_normalization(site):
    http, _, _ = site
    key = {"Idempotency-Key": "page-identity"}
    body = dict(message="昨天弹幕数", context=dict(videoId="1001", videoTitle=None))
    reply = (await http.post(BASE + "/runs", json=body, headers=key)).raise_for_status()
    body["context"]["videoTitle"] = ""
    repeated = (await http.post(BASE + "/runs", json=body, headers=key)).raise_for_status()
    assert repeated.json()["runId"] == reply.json()["runId"]
    (await http.get(reply.headers["location"] + "/events")).raise_for_status()
    page = BASE + "/sessions/" + reply.json()["sessionId"] + "/messages"
    first = (await http.get(page)).raise_for_status().json()
    assert first and (await http.get(page + "?before=")).json() == first
    for value in ["1.0", "2_0", "abc"]:
        invalid(await http.get(page, params={"before": value}))


async def test_idempotent_replay_of_pre_upgrade_explicit_null_title(site):
    http, svc, user = site
    key = "old-null"
    body = dict(message="昨天弹幕数", context=dict(videoId="1001", playbackMs=1))
    old, fresh = await svc.ledger.admit(user, body, key)
    assert fresh
    headers = {"Idempotency-Key": key}
    for title in (None, ""):
        body["context"]["videoTitle"] = title
        repeated = (await http.post(BASE + "/runs", json=body, headers=headers)).raise_for_status()
        assert repeated.json()["runId"] == old["snapshot"]["runId"]
    for changed in ({"videoTitle": "新标题"}, {"videoId": "1002"}, {"playbackMs": 2}):
        conflict = await http.post(
            BASE + "/runs", json={**body, "context": {**body["context"], **changed}}, headers=headers
        )
        assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"


@pytest.mark.parametrize("change", ["logout", "switched", "revoked"])
async def test_replay_stops_between_two_frames_of_one_authorized_batch(site, monkeypatch, change):
    http, svc, user = site
    url, snap = await submit(http)
    (await http.get(url + "/events")).raise_for_status()
    rid = snap["runId"]
    other = await svc.bridge.principal("other")
    stream = RunEvents(None, svc, user, rid, 0)
    stream.first = await svc.record(user, rid)
    stream.deadline = float("inf")
    assert len(stream.first["events"]) > 1
    assert (await anext(stream.body_iterator)).startswith("id:1\n")

    async def identity(_):
        if change == "logout":
            raise AgentError("UNAUTHORIZED", 401)
        return other if change == "switched" else user

    async def check(p, meta):
        assert p == user and change == "revoked" and meta["videoId"] == "1001"
        raise AgentError("FORBIDDEN", 403)

    monkeypatch.setattr(svc.bridge, "base_url", "https://example.invalid")
    monkeypatch.setattr(svc, "authenticate", identity)
    monkeypatch.setattr(svc, "check_meta", check)
    assert not [frame async for frame in stream.body_iterator]


async def test_validate_utf16_and_reject_ill_formed_body(site):
    http, _, _ = site
    for extra in [
        {"modelId": "🌱" * 33},
        {"message": "🌱" * 1001},
        {"context": {"videoId": "1001", "videoTitle": "🌱" * 81}},
        {"context": {"videoId": "1001", "sourceVersion": "?" * 64}},
        {"context": {"videoId": str(2**63)}},
    ]:
        invalid(await http.post(BASE + "/runs", json={"message": "你好", **extra}))
    for payload in [b'{"message": "\xff"}', b'{"message":"\\ud800"}', b'{"message":NaN}']:
        invalid(
            await http.post(BASE + "/runs", content=payload, headers={"Content-Type": "application/json"})
        )


@pytest.mark.parametrize("site", [False, True], indirect=True, ids=["inline", "private"])
async def test_artifact_wire_hash_and_private_integrity(site, tmp_path):
    http, svc, user = site
    url, snap = await submit(http, "给视频1001生成观众反馈报告")
    (await http.get(url + "/events")).raise_for_status()
    [item] = (await http.get(url + "/artifacts")).raise_for_status().json()
    aid = item["artifactId"]
    assert aid == item["id"] and item["mediaType"] == "text/html"
    assert not (item.keys() & {"content", "_private", "key"})
    blob = (await http.get(url + "/artifacts/" + aid)).raise_for_status()
    html = (await http.get(url + "/reports/" + aid)).raise_for_status()
    assert blob.headers["content-type"].startswith("text/plain")
    assert html.headers["content-type"].startswith("text/html")
    assert blob.content == html.content
    assert item["sizeBytes"] == len(blob.content)
    assert item["sha256"] == hashlib.sha256(blob.content).hexdigest()
    for reply in [blob, html]:
        assert reply.headers["cache-control"] == "no-store"
        assert reply.headers["x-content-type-options"] == "nosniff"
    csp = html.headers["content-security-policy"]
    assert "sandbox" in csp and "default-src 'none'" in csp and "allow-scripts" not in csp
    if svc.settings.artifact_dir:
        [stored] = (await svc.store.get(user.owner, "artifacts", snap["runId"]))["items"]
        (tmp_path / stored["_private"]["key"]).write_bytes(b"corrupt")
        for suffix in ["/artifacts", "/artifacts/" + aid, "/reports/" + aid]:
            error = await http.get(url + suffix)
            assert error.status_code == 503 and error.json()["code"] == "ARTIFACT_UNAVAILABLE"


async def test_memory_job_metadata_is_real_and_consistent(site):
    http, _, _ = site
    url, snap = await submit(http, "请记住我的偏好：先举例")
    (await http.get(url + "/events")).raise_for_status()
    [job] = (await http.get(url + "/memory-jobs")).raise_for_status().json()
    assert job["run_id"] == snap["runId"] and job["trace_id"] == snap["traceId"]
    assert job["model_calls"] == 0 and job["model_version"] is None
    assert job["error_code"] is None and job["decision_counts"] == {"ADD": 1}
    assert datetime.fromisoformat(job["created_at"]) >= datetime.fromisoformat(snap["createdAt"])
    assert [job] == (await http.get(url + "/memory")).json()["jobs"]


def test_legacy_failed_job_no_invented_timestamp_or_internal_fields():
    job = dict(id="j", runId="r", status="FAILED", attempts=1, errorCode="INVALID_REQUEST", private="hidden")
    wire = job_view(job, {"traceId": "t"})
    assert wire["state"] == "DEAD" and wire["error_code"] == wire["errorCode"]
    assert wire["created_at"] is None and "private" not in wire
