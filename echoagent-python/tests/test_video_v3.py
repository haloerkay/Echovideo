"""Offline evidence, dispatch, and grant-renewal regressions."""

import base64
from datetime import date, timedelta
from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image

from echoagent.config import Settings
from echoagent.contracts import AgentError, Task
from echoagent.service import Service
from echoagent.video import (
    admit_transcript,
    analyze,
    analyze_current,
    execute,
    report_pictures,
    stop_workers,
)
from echoagent.video.bridge import digest, now, video
from echoagent.video.materials import cache_id
from echoagent.video.notes import NotesWorker, find, poll_notes
from echoagent.video.production import WORK, poll_transcripts


@pytest.fixture
async def env(monkeypatch):
    monkeypatch.setenv("ECHO_VIDEO_REUSE", "1")
    monkeypatch.setenv("ECHO_VIDEO_TRANSCRIPT_WORKER", "1")
    svc = Service(Settings())
    await svc.start()
    try:
        await stop_workers(svc)
        yield svc, video(svc), await svc.bridge.principal("demo")
    finally:
        await svc.close()


def task(p, message="刚才讲了什么", playback=40_000):
    return Task("r", "s", p, message, {"videoId": "1001", "playbackMs": playback}, date(2026, 12, 24))


async def test_reuse_keeps_full_original_evidence_and_overlapping_tail(env, monkeypatch):
    svc, v, p = env
    sample = v.sample
    intervals = []

    async def count(user, source, a, b, count):
        intervals.append((a, b))
        return await sample(user, source, a, b, count)

    monkeypatch.setattr(v, "sample", count)
    first = await analyze(svc, p, "1001", 0, 30000)
    result = await execute(svc, task(p))
    assert intervals == [(0, 30000), (29000, 40000)]
    assert [row["id"] for row in result.evidence] == ["e1", "e2"]
    assert result.evidence[0]["videoContent"] == first
    assert "1 秒重叠" in result.text and "00:10–00:40" in result.text
    explicit = await execute(svc, task(p, "视频第10秒到40秒讲了什么"))
    assert len(explicit.evidence) == 1 and intervals[-1] == (10000, 40000)
    assert (await execute(svc, task(p, "视频第10到20秒和第30到40秒讲了什么"))).clarification
    assert len((await execute(svc, task(p, "重新分析刚才讲了什么"))).evidence) == 1
    assert len((await execute(svc, task(p, "读取刚才屏幕文字"))).evidence) == 1
    assert (await execute(svc, task(p, "刚才的视频内容报告"))).artifacts
    clamped = await execute(svc, task(p, playback=99999))
    assert clamped.evidence[-1]["videoContent"]["endMs"] == 75000


@pytest.mark.parametrize(
    "case", ["account", "parallel", "missing", "digest", "range", "age", "future", "short"]
)
async def test_unusable_references_fall_back_to_exact_window(env, case):
    svc, v, p = env
    source = await v.source(p, "1001")
    end = {"future": 41000, "short": 24999}.get(case, 30000)
    await analyze(svc, p, "1001", 0, end)
    key = (p.owner, "video_cache", cache_id(v, p, source, 0, end))
    if case == "account":
        p = await svc.bridge.principal("other")
    if case == "parallel":
        v.parallel = True
    if case == "missing":
        async with svc.store.transaction() as tx:
            await tx.delete(*key)
    if case == "age":
        group = next(iter(v.recent))
        v.recent[group] = (0, v.recent[group][1])
    if case in {"digest", "range"}:
        entry = await svc.store.get(*key)
        entry["facts"]["endMs"] = 99999
        if case == "range":
            entry["digest"] = digest(entry["facts"])
        await svc.store.put(*key, entry)
    parts = await analyze_current(svc, p, "1001", 10000, 40000)
    assert [(item["startMs"], item["endMs"]) for item in parts] == [(10000, 40000)]


async def test_reuse_rechecks_access_after_tail(env, monkeypatch):
    svc, v, p = env
    await analyze(svc, p, "1001", 0, 30000)
    source = v.source
    checks = []

    async def authorize(*args):
        checks.append(True)
        if len(checks) == 5:
            raise AgentError("FORBIDDEN", 403)
        return await source(*args)

    monkeypatch.setattr(v, "source", authorize)
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await analyze_current(svc, p, "1001", 10000, 40000)


@pytest.fixture
def jpeg():
    buf = BytesIO()
    Image.new("RGB", (640, 360), "navy").save(buf, "JPEG", comment=b"private-metadata")
    return base64.b64encode(buf.getvalue()).decode("ascii")


async def receipt(svc, v, p, jpeg, monkeypatch):
    sample = v.sample

    async def media(*args):
        result = await sample(*args)
        for frame in result["frames"]:
            frame["jpegBase64"] = jpeg
        result["frames"][-1]["jpegBase64"] = "/9g="
        return result

    monkeypatch.setattr(v, "sample", media)
    return await analyze(svc, p, "1001", 0, 30000)


async def test_report_needs_matching_receipt_and_bounded_jpegs(env, monkeypatch, jpeg):
    svc, v, p = env
    facts = await receipt(svc, v, p, jpeg, monkeypatch)
    assert "jpegBase64" not in str(facts)
    t = facts["sampledAtMs"][0]
    exact = []

    async def frame(user, source, at):
        assert user == p
        exact.append(at)
        if at == 11:
            raise AgentError("VIDEO_CONTENT_UNAVAILABLE", 503)
        return {"atMs": at if at != 12 else 14, "jpegBase64": jpeg}

    monkeypatch.setattr(v, "frame", frame)
    result = await report_pictures(svc, p, facts, [-1, 30000, True, t, 10, 10, 11, 12, 13])
    assert exact == [10, 11, 12] and set(result["exactFrames"]) == {str(t), "10"}
    assert len(result["thumbnails"]) == 5
    for row in result["thumbnails"]:
        data = base64.b64decode(row["jpegBase64"], validate=True)
        assert b"private-metadata" not in data and len(data) <= 18000
        with Image.open(BytesIO(data)) as image:
            assert image.format == "JPEG" and max(image.size) <= 384
    empty = {"thumbnails": [], "exactFrames": {}}
    viewer = await svc.bridge.principal("other")
    assert await report_pictures(svc, viewer, facts, [1]) == empty
    assert await report_pictures(svc, p, {**facts, "summary": "tampered"}, [1]) == empty
    source = await v.source(p, "1001")
    key = (p.owner, "video_cache", cache_id(v, p, source, 0, 30000))
    row = await svc.store.get(*key)
    row["thumbnails"][0]["jpegBase64"] = jpeg
    await svc.store.put(*key, row)
    assert await report_pictures(svc, p, facts) == empty


async def test_report_rechecks_access_after_sampling(env, monkeypatch, jpeg):
    svc, v, p = env
    facts = await receipt(svc, v, p, jpeg, monkeypatch)

    async def revoked(*a):
        raise AgentError("FORBIDDEN", 403)

    async def frame(user, source, at):
        monkeypatch.setattr(v, "source", revoked)
        return {"atMs": at, "jpegBase64": jpeg}

    monkeypatch.setattr(v, "frame", frame)
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await report_pictures(svc, p, facts, [1])


async def test_only_bound_submission_renews_before_claim(env):
    svc, v, p = env
    source = await v.source(p, "2001")
    opts = dict(request_id=uuid4(), source_version=source["sourceVersion"], start=0, end=30000, anchor=30000)
    job = await admit_transcript(svc, p, "2001", **opts)
    key = (*WORK, job)
    old = await svc.store.get(*key)
    old["deadline"] = old["grant"]["expiresAt"] = (now() + timedelta(seconds=10)).isoformat()
    await svc.store.put(*key, old)
    viewer = await svc.bridge.principal("other")
    assert job == await admit_transcript(svc, viewer, "2001", **{**opts, "request_id": uuid4()})
    assert await svc.store.get(*key) == old
    assert job == await admit_transcript(svc, p, "2001", **opts)
    renewed = await svc.store.get(*key)
    assert renewed["attempts"] == 0 and renewed["fence"] == old["fence"] + 1
    assert renewed["grant"]["id"] != old["grant"]["id"]
    await poll_transcripts(v)
    assert (await svc.store.get(*key))["status"] == "SUCCEEDED"


async def test_notes_delays_only_before_dispatch_and_renews_retry_grant(env, monkeypatch):
    svc, v, p = env
    identity = await v.identity(p, "2001")
    job = await find(v, p, identity, None, True, "notes")
    grant = await v.grant(identity, context=job["context"])
    grant["expiresAt"] = (now() + timedelta(seconds=5)).isoformat()
    worker = NotesWorker(v, p.owner, job)
    await worker.save(retryGrant={"name": "audio:u-0", "grant": grant})
    ids = []

    async def interrupted(token, *args):
        ids.append(token["id"])
        raise AgentError("VIDEO_CONTENT_UNAVAILABLE", 503)

    monkeypatch.setattr(v, "processing_media", interrupted)
    await worker.run()
    row = await svc.store.get(*worker.key)
    assert row["status"] == "QUEUED" and row["preparationRetries"] == 1
    assert not row["calls"] and row["reserved"] == 0 and grant["id"] not in ids
    await poll_notes(v)
    assert not v.pending_notes
    row["nextAttemptAt"] = (now() - timedelta(seconds=1)).isoformat()
    await svc.store.put(*worker.key, row)
    await NotesWorker(v, p.owner, row).run()
    failed = await svc.store.get(*worker.key)
    assert failed["status"] == "FAILED" and len(ids) == 2 and not failed["calls"]


async def test_renewal_cannot_bypass_revocation_or_missing_dispatch_receipt(env, monkeypatch):
    svc, v, p = env
    source = await v.source(p, "2001")
    opts = dict(request_id=uuid4(), source_version=source["sourceVersion"], start=0, end=30000, anchor=30000)
    job = await admit_transcript(svc, p, "2001", **opts)
    key = (*WORK, job)
    old = await svc.store.get(*key)
    old["deadline"] = old["grant"]["expiresAt"] = (now() + timedelta(seconds=10)).isoformat()
    await svc.store.put(*key, old)

    async def reject(*args):
        raise AgentError("FORBIDDEN", 403)

    async def grant(*args, **kwargs):
        pytest.fail("Never reissue a revoked or uncertain grant")

    monkeypatch.setattr(v, "checkpoint", reject)
    monkeypatch.setattr(v, "grant", grant)
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await admit_transcript(svc, p, "2001", **opts)
    old.pop("grant")
    await svc.store.put(*key, {**old, "status": "UNKNOWN", "dispatched": True})
    with pytest.raises(AgentError, match="OPERATION_RESULT_UNKNOWN"):
        await admit_transcript(svc, p, "2001", **opts)


async def test_heartbeat_must_not_erase_concurrent_dispatch(env, monkeypatch):
    import asyncio

    from echoagent.store import Tx
    from echoagent.video import production

    svc, v, p = env
    source = await v.source(p, "2001")
    opts = dict(request_id=uuid4(), source_version=source["sourceVersion"], start=0, end=30000, anchor=30000)
    job = await admit_transcript(svc, p, "2001", **opts)
    key = (*WORK, job)
    marker, allow_commit = asyncio.Event(), asyncio.Event()
    real_put, real_wait = Tx.put, asyncio.wait

    async def put(tx, *args):
        await real_put(tx, *args)
        if args[:3] == key and args[3].get("dispatched") and not marker.is_set():
            marker.set()
            await allow_commit.wait()

    async def race(tasks, *, timeout):
        if not marker.is_set():
            await marker.wait()
            allow_commit.set()
            return set(), set(tasks)
        return await real_wait(tasks, timeout=timeout)

    async def simulate_loss(*args):
        raise asyncio.CancelledError

    monkeypatch.setattr(Tx, "put", put)
    monkeypatch.setattr(production.asyncio, "wait", race)
    monkeypatch.setattr(production, "processing_transcript", simulate_loss)
    async with asyncio.timeout(2):
        with pytest.raises(asyncio.CancelledError):
            await production.process(v, job, await svc.store.get(*key))
    assert (await svc.store.get(*key))["dispatched"]


async def test_feedback_html_uses_matching_video_receipt(env, monkeypatch, jpeg):
    from echoagent.feedback.pictures import attach_pictures, picture_html

    svc, v, p = env
    facts = await receipt(svc, v, p, jpeg, monkeypatch)
    selected = facts["sampledAtMs"][0]
    report = {
        "videoDetails": {
            k: facts[k]
            for k in (
                "videoId",
                "sourceVersion",
                "startMs",
                "endMs",
                "sampledAtMs",
                "coverage",
                "summary",
                "moments",
            )
        },
        "topics": [{"id": "a", "kind": "THEME", "representatives": [], "selectedFrameMs": [selected]}],
    }
    await attach_pictures(svc, p, report)
    topic = report["topics"][0]
    assert topic["picture"]["atMs"] == selected
    html = picture_html(topic["picture"], topic["pictureCaption"])
    assert "data:image/jpeg;base64," in html and "采样画面" in html
    assert jpeg not in html
