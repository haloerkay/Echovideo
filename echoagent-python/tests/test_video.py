"""No network, external models, ffmpeg, or database server."""

import asyncio
import json
from datetime import date, timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from echoagent.config import Settings
from echoagent.contracts import AgentError, Task
from echoagent.service import Service
from echoagent.video import analyze, execute, matches, prepare_transcript, router
from echoagent.video.analysis import observations, timed
from echoagent.video.bridge import now, video, window
from echoagent.video.index import index
from echoagent.video.notes import RESERVATION, NotesWorker, find, retry
from echoagent.video.transcripts import Query, namespace, read


@pytest.fixture
async def env(monkeypatch):
    for name in ("TRANSCRIPT_QUERY", "TRANSCRIPT_CHAT", "NOTES"):
        monkeypatch.delenv("ECHO_VIDEO_" + name, raising=False)
    svc = Service(Settings())
    await svc.start()
    try:
        yield svc, video(svc), await svc.bridge.principal("demo")
    finally:
        await svc.close()


@pytest.fixture
async def api(env):
    app = FastAPI()
    app.state.service = env[0]
    app.include_router(router)

    @app.exception_handler(AgentError)
    async def error(request, exc):
        return JSONResponse({"code": exc.code}, status_code=exc.status)

    async with httpx.AsyncClient(
        base_url="http://test",
        transport=httpx.ASGITransport(app=app),
        headers={"Authorization": "Bearer demo"},
    ) as client:
        yield client


def task(p, message, vid="1001", **context):
    return Task(str(uuid4()), "session", p, message, {"videoId": vid, **context}, date(2026, 12, 24))


async def test_chat_boundaries_and_private_video(env):
    svc, v, p = env
    for message in (
        "概括视频1001的主要内容。",
        "只看视频1001第10秒到第20秒发生了什么。",
        "视频1001里这个一闪而过的动作发生在哪？",
        "这个片段说了什么？",
    ):
        assert matches(message)
    assert (await execute(svc, task(p, "刚才讲了什么"))).clarification
    out = await execute(svc, task(p, "刚才讲了什么", playbackMs=75000))
    facts = out.evidence[0]["videoContent"]
    assert facts["startMs"] == 45000 and facts["endMs"] == 75000
    assert len(facts["sampledAtMs"]) == 6
    out = await execute(svc, task(p, "只看视频1001第10秒到第20秒发生了什么。", playbackMs=75000))
    assert out.evidence[0]["videoContent"]["startMs"] == 10000
    assert out.evidence[0]["videoContent"]["endMs"] == 20000
    out = await execute(svc, task(p, "读取刚才屏幕文字", playbackMs=75000))
    assert not out.evidence[0]["videoContent"]["transcript"]
    assert "画面字幕" in out.text
    out = await execute(svc, task(p, "概括视频1002的主要内容。", vid="1002"))
    assert "无法确认对白" in out.text
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await v.identity(p, "1002")
    out = await execute(svc, task(p, "生成视频内容报告"))
    assert out.artifacts[0]["mediaType"] == "text/html"
    assert out.evidence[0]["videoContent"]["sourceVersion"] in out.artifacts[0]["content"]
    with pytest.raises(AgentError, match="VIDEO_VERSION_CHANGED"):
        await execute(svc, task(p, "概括视频1001的主要内容。", sourceVersion="c" * 64))


def test_model_output_must_be_anchored():
    data = {
        "summary": "summary",
        "moments": [{"atMs": 0, "observation": "x"}, {"atMs": 510, "observation": "y"}],
    }
    assert observations(data, [200, 510], 0, False)["moments"][0]["atMs"] == 200
    with pytest.raises(AgentError):
        observations(data, [200, 520], 0, False)
    clip = timed({"text": "x"}, 900, 2100)
    assert clip["precision"] == "CLIP" and clip["segments"] == [{"text": "x", **window(900, 2100)}]
    precise = timed({"text": "x", "segments": [{"start": 0.0009, "end": 0.0011, "text": "x"}]}, 900, 2100)
    assert precise["segments"][0] == {"text": "x", **window(900, 902)}
    with pytest.raises(AgentError):
        timed({"text": "x", "segments": [{"start": 0, "end": 1.201, "text": "x"}]}, 900, 2100)


async def test_shared_flight_and_source_swap(env, monkeypatch):
    svc, v, p = env
    sample = v.sample
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def controlled(*args):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return await sample(*args)

    monkeypatch.setattr(v, "sample", controlled)
    first = asyncio.create_task(analyze(svc, p, "1001"))
    await started.wait()
    next_reader = asyncio.create_task(analyze(svc, p, "1001"))
    first.cancel()
    release.set()
    await asyncio.gather(first, return_exceptions=True)
    assert (await next_reader)["videoId"] == 1001
    await analyze(svc, p, "1001")
    assert calls == 1
    await analyze(svc, p, "1001", refresh=True)
    await analyze(svc, await svc.bridge.principal("other"), "1001")
    assert calls == 3

    async def swap(*args):
        media = await sample(*args)
        old = v.source

        async def new(*args):
            return {**await old(*args), "sourceVersion": "b" * 64}

        monkeypatch.setattr(v, "source", new)
        return media

    monkeypatch.setattr(v, "sample", swap)
    with pytest.raises(AgentError, match="VIDEO_VERSION_CHANGED"):
        await analyze(svc, p, "1001", 100, 3000)


async def test_transcript_endpoints_recheck_clip_coverage(api, env):
    svc, v, p = env
    url = "/videos/1001/transcript"
    identity = (await api.get(url + "/identity")).json()
    version = identity["asset"]["sourceVersion"]
    q = {"sourceVersion": version, "mode": "CURRENT", "anchorMs": 45000}
    result = (await api.post(url + "/query", json=q)).json()
    assert result["status"] == "PARTIAL"
    assert result["missingRanges"] == [window(30000, 45000)]
    assert "DEPENDENCY_OUTSIDE_WINDOW" in result["limitations"]
    item = result["excerpts"][0]
    req = {"context": q, "citationId": item["citationId"]}
    assert (await api.post(url + "/citation", json=req)).json() == item
    req["context"] = {"mode": "INTERVAL", "sourceVersion": version, **window(10000, 30000)}
    assert (await api.post(url + "/citation", json=req)).status_code == 404
    assert (await api.post(url + "/query", json={**q, "sourceVersion": "a" * 64})).status_code == 409
    out = await execute(svc, task(p, "读取刚才的转写", sourceVersion=version, playbackMs=45000))
    assert out.evidence[0]["transcript"]["fragments"] == [item]
    assert (await api.get("/videos/1002/transcript/identity")).status_code == 403
    v.transcripts = False
    assert (await api.get(url + "/identity")).status_code == 404


async def test_transcription_is_explicit_and_digest_verified(env):
    svc, v, p = env
    identity = await v.identity(p, "2001")
    version = identity["asset"]["sourceVersion"]
    q = Query(sourceVersion=version, mode="CURRENT", anchorMs=30000)
    assert (await read(v, p, "2001", q))["status"] == "NOT_READY"
    args = {"request_id": uuid4(), "source_version": version, "start": 0, "end": 30000, "anchor": 30000}
    with pytest.raises(AgentError, match="INVALID_REQUEST"):
        await prepare_transcript(svc, p, "2001", **{**args, "anchor": 20000})
    job = await prepare_transcript(svc, p, "2001", **args)
    assert await prepare_transcript(svc, p, "2001", **args) == job
    assert (await read(v, p, "2001", q))["status"] == "READY"
    key = (*namespace(v, identity), job)
    row = await svc.store.get(*key)
    row["body"]["transcript"]["rawText"] = "unauthorized"
    await svc.store.put(*key, row)
    assert (await read(v, p, "2001", q))["limitations"] == ["RESULT_UNAVAILABLE"]


async def test_index_cancellation_wins_and_rebuilds(api, env, monkeypatch):
    _, v, _ = env
    url = "/videos/1001/index"
    assert (await api.get(url)).json() == {"status": "NOT_INDEXED", "chunks": []}
    sample = v.sample
    begun = asyncio.Event()
    release = asyncio.Event()

    async def blocked(*args):
        begun.set()
        await release.wait()
        return await sample(*args)

    monkeypatch.setattr(v, "sample", blocked)
    original = (await api.post(url)).json()
    await begun.wait()
    assert (await api.post(url)).json()["jobId"] == original["jobId"]
    assert (await api.delete(url)).json()["status"] == "CANCELLED"
    release.set()
    async with asyncio.timeout(2):
        while v.index_users:
            await asyncio.sleep(0.001)
    assert (await api.get(url)).json()["status"] == "CANCELLED"
    assert (await api.post(url)).json()["jobId"] != original["jobId"]
    async with asyncio.timeout(2):
        while v.index_users:
            await asyncio.sleep(0.001)
    assert (await api.get(url)).json()["status"] == "READY"


async def test_stale_index_generation(env):
    svc, v, p = env
    source = await v.source(p, "1001")
    old = (now() - timedelta(seconds=300)).isoformat()
    await svc.store.put(
        p.owner, "video_index", "1001", {**source, "status": "RUNNING", "deadline": old, "updatedAt": old}
    )
    result = await index(svc, p, "1001", "GET")
    assert result["errorCode"] == "INDEX_INTERRUPTED"
    await svc.store.put(
        p.owner, "video_index", "1001", {**result, "sourceVersion": "x", "chunks": [{"text": "old"}]}
    )
    stale = await index(svc, p, "1001", "GET")
    assert stale["status"] == "STALE" and stale["chunks"] == []


async def test_notes_all_routes_are_owner_and_version_bound(api, env):
    svc, v, p = env
    url = "/videos/1001/notes"
    first = (await api.get(url)).json()
    assert first["status"] == "NOT_STARTED"
    body = {"sourceVersion": first["sourceVersion"]}
    headers = {"Idempotency-Key": "a"}
    requests = await asyncio.gather(
        *(api.post(url, json=body, headers={"Idempotency-Key": k}) for k in ("a", "b", "a"))
    )
    assert all(r.status_code == 202 for r in requests)
    assert len({r.json()["jobId"] for r in requests}) == 1
    jid = requests[0].json()["jobId"]
    path = url + "/" + jid
    async with asyncio.timeout(3):
        while v.pending_notes:
            await asyncio.sleep(0.005)
    assert (await api.get(path)).json()["status"] == "READY"
    assert (await api.get(path, headers={"Authorization": "Bearer other"})).json()[
        "code"
    ] == "NOTES_NOT_FOUND"
    assert (await api.post(path + "/retry")).json()["code"] == "NOTES_RETRY_UNAVAILABLE"
    duplicate = await api.post(
        "/videos/2001/notes",
        headers=headers,
        json={"sourceVersion": (await v.identity(p, "2001"))["asset"]["sourceVersion"]},
    )
    assert duplicate.json()["code"] == "NOTES_IDEMPOTENCY_CONFLICT"
    document = (await api.get(path + "/document")).json()
    units = document["coverage"]["units"]
    assert len(units) == 3 and units[1]["dependency"] == window(29000, 61000)
    for unit, section in zip(units, document["sections"], strict=True):
        assert unit["sampledAtMs"] and len(unit["sampledAtMs"]) <= 4
        for block in section["blocks"]:
            assert block["citations"][0]["range"] == unit["dependency"]
    await svc.store.put(p.owner, "notes_document", jid, {**document, "title": "tampered"})
    assert (await api.get(path + "/document")).json()["code"] == "NOTES_SOURCE_CONFLICT"


async def test_unknown_charge_requires_expired_lease_and_retry_is_fenced(env):
    svc, v, p = env
    identity = await v.identity(p, "1001")
    job = await find(v, p, identity, None, True, "retry")
    worker = NotesWorker(v, p.owner, job)
    await worker.save(
        status="RUNNING",
        leaseUntil=(now() + timedelta(seconds=60)).isoformat(),
        reserved=RESERVATION,
        calls={"audio:u-0": {"state": "DISPATCHING", "attempts": 1}},
    )
    await worker.run()
    assert (await svc.store.get(*worker.key))["status"] == "RUNNING"
    await worker.save(leaseUntil=(now() - timedelta(seconds=1)).isoformat())
    await worker.run()
    old = await svc.store.get(*worker.key)
    assert old["status"] == "PARTIAL" and old["calls"]["audio:u-0"]["state"] == "UNKNOWN"
    resumed = await retry(v, p.owner, old)
    assert resumed["used"] == RESERVATION and resumed["reserved"] == 0
    assert resumed["calls"]["audio:u-0"]["state"] == "UNKNOWN_CHARGED"
    with pytest.raises(AgentError, match="NOTES_RETRY_UNAVAILABLE"):
        await retry(v, p.owner, old)


async def test_real_bridge_string_longs_and_secret_isolation(monkeypatch, tmp_path):
    version = "b" * 64
    token = "service-only-" + "x" * 32
    file = tmp_path / "processing"
    file.write_text(token)
    monkeypatch.setenv("ECHO_CONTENT_PROCESSING_TOKEN_FILE", str(file))
    monkeypatch.setenv("ECHO_VIDEO_MODEL", "vision-v1")
    monkeypatch.setenv("ECHO_VIDEO_BASE_URL", "https://models.invalid/v1")
    monkeypatch.setenv("ECHO_VIDEO_API_KEY", "model-secret")
    source = {"videoId": "1001", "durationMs": "75000", "sourceVersion": version}
    asset = {
        "videoId": "1001",
        "tenantId": "website",
        "sourceVersion": version,
        "authorizationDomain": "public",
        "revocationEpoch": "2",
    }
    stages = []

    def mock(request):
        path = request.url.path
        if request.url.host == "models.invalid":
            assert request.headers["authorization"] == "Bearer model-secret"
            assert b"viewer-secret" not in request.content and token.encode() not in request.content
            return httpx.Response(
                200, json={"choices": [{"message": {"content": '{"summary":"real","moments":[]}'}}]}
            )
        assert path.startswith("/internal/agent/")
        if "processing" in path:
            assert request.headers["x-content-processing-token"] == token
            assert "authorization" not in request.headers
            payload = json.loads(request.content)
            if path.endswith("grants"):
                return httpx.Response(
                    200,
                    json={
                        "id": payload["requestId"],
                        "asset": asset,
                        "expiresAt": (now() + timedelta(seconds=60)).isoformat(),
                    },
                )
            stages.append(payload["checkpoint"])
            return httpx.Response(200)
        assert request.headers["authorization"] == "Bearer viewer-secret"
        assert "x-content-processing-token" not in request.headers
        if path.endswith("/video-content-media"):
            assert request.url.params["maxFrames"] == "6"
            obj = {
                "source": source,
                "startMs": "0",
                "endMs": "75000",
                "frames": [{"atMs": "1", "jpegBase64": "/9g="}],
            }
        else:
            obj = {
                "principal": {"tenantId": "website", "userId": "123"},
                "authorize-readable": {"videoIds": ["1001"]},
                "video-source": source,
                "content-identity": {"asset": asset, "durationMs": "75000"},
            }[path.split("/")[-1]]
        return httpx.Response(200, json=obj)

    svc = Service(Settings(bridge_url="https://website.invalid"), httpx.MockTransport(mock))
    await svc.start()
    try:
        p = await svc.bridge.principal("viewer-secret")
        v = video(svc)
        identity = await v.identity(p, "1001")
        assert identity["asset"]["revocationEpoch"] == 2
        await v.checkpoint(await v.grant(identity), "ADMISSION")
        assert stages == ["ADMISSION"]
        assert (await analyze(svc, p, "1001"))["summary"] == "real"
        v.key = ""
        with pytest.raises(AgentError, match="VIDEO_MODEL_UNAVAILABLE"):
            await analyze(svc, p, "1001")
    finally:
        await svc.close()


async def test_transcript_recovery_checks_staged_receipt_before_call(env, monkeypatch):
    svc, v, p = env
    identity = await v.identity(p, "2001")
    request = uuid4()
    key = ("video-workers", "transcription", str(request))
    args = {
        "request_id": request,
        "source_version": identity["asset"]["sourceVersion"],
        "start": 0,
        "end": 30000,
        "anchor": 30000,
    }
    checkpoint = v.checkpoint

    async def interrupt(grant, stage):
        if stage == "COMMIT":
            raise AgentError("BUSINESS_UNAVAILABLE", 503)
        await checkpoint(grant, stage)

    monkeypatch.setattr(v, "checkpoint", interrupt)
    with pytest.raises(AgentError, match="BUSINESS_UNAVAILABLE"):
        await prepare_transcript(svc, p, "2001", **args)
    q = Query(sourceVersion=args["source_version"], mode="CURRENT", anchorMs=30000)
    assert (await read(v, p, "2001", q))["status"] == "NOT_READY"
    stage = await svc.store.get(*key)
    assert stage["staged"]["digest"] and stage["fence"] == 1
    stage["leaseUntil"] = (now() - timedelta(minutes=5)).isoformat()
    await svc.store.put(*key, stage)
    monkeypatch.setattr(v, "checkpoint", checkpoint)

    async def forbidden(*args):
        pytest.fail("Staged evidence should not trigger a second media or ASR call")

    monkeypatch.setattr(v, "processing_media", forbidden)
    await prepare_transcript(svc, p, "2001", **args)
    assert (await svc.store.get(*key))["fence"] == 2
    assert (await read(v, p, "2001", q))["status"] == "READY"


async def test_transcript_epoch_change_rejects_delivery(env, monkeypatch):
    _, v, p = env
    original = await v.identity(p, "1001")
    q = Query(sourceVersion=original["asset"]["sourceVersion"], mode="CURRENT", anchorMs=75000)
    current = {**original, "asset": {**original["asset"], "revocationEpoch": 2}}
    responses = iter([original, current])

    async def swap(*args):
        return next(responses)

    monkeypatch.setattr(v, "identity", swap)
    with pytest.raises(AgentError, match="VIDEO_VERSION_CHANGED"):
        await read(v, p, "1001", q)


async def test_notes_rejected_quality_and_retry_keeps_material(env, monkeypatch):
    svc, v, p = env
    identity = await v.identity(p, "1001")
    job = await find(v, p, identity, None, True, "reject")
    worker = NotesWorker(v, p.owner, job)
    normal = NotesWorker.summarize

    async def reject(self, doc):
        async def invalid(_):
            return {"passed": False, "overview": ""}

        return await self.call("summary", None, invalid)

    monkeypatch.setattr(NotesWorker, "summarize", reject)
    await worker.run()
    old = await svc.store.get(*worker.key)
    assert old["status"] == "PARTIAL" and old["error"] == "NOTES_QUALITY_REJECTED"
    assert await svc.store.get(p.owner, "notes_document", job["id"]) is None
    monkeypatch.setattr(NotesWorker, "summarize", normal)

    async def forbidden(*args):
        pytest.fail("Committed sources must not be extracted twice on a quality retry")

    monkeypatch.setattr(v, "processing_media", forbidden)
    resumed = await retry(v, p.owner, old)
    await NotesWorker(v, p.owner, resumed).run()
    result = await svc.store.get(*worker.key)
    assert result["status"] == "READY"
    assert result["calls"]["summary"]["attempts"] == 2


async def test_notes_audio_missing_blocks_publication(env, monkeypatch):
    svc, v, p = env
    identity = await v.identity(p, "1001")
    job = await find(v, p, identity, None, True, "no-audio")

    async def no_audio(*args):
        raise AgentError("CONTENT_AUDIO_UNAVAILABLE")

    monkeypatch.setattr(v, "processing_media", no_audio)
    worker = NotesWorker(v, p.owner, job)
    await worker.run()
    result = await svc.store.get(*worker.key)
    assert result["status"] == "FAILED" and result["error"] == "CONTENT_AUDIO_UNAVAILABLE"
    assert not result["calls"]
    assert await svc.store.get(p.owner, "notes_document", job["id"]) is None


async def test_refresh_cannot_be_overwritten_by_stale_flight(env, monkeypatch):
    svc, v, p = env
    started = asyncio.Event()
    release = asyncio.Event()
    n = 0

    async def reverse_order(*args, **kwargs):
        nonlocal n
        n += 1
        label = str(n)
        if n == 1:
            started.set()
            await release.wait()
        return {"summary": label, "moments": [], "sampledAtMs": [1]}

    monkeypatch.setattr("echoagent.video.analysis.visual", reverse_order)
    older = asyncio.create_task(analyze(svc, p, "1001"))
    await started.wait()
    refreshed = await analyze(svc, p, "1001", refresh=True)
    release.set()
    assert (await older)["summary"] == "1"
    assert refreshed["summary"] == "2"
    assert await analyze(svc, p, "1001") == refreshed
