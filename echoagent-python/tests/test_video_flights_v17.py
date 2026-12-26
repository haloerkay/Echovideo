"""Local deterministic transport, plus optional two independent MySQL pools."""

import asyncio
import base64
import io
import json
import multiprocessing
import wave
from contextlib import asynccontextmanager
from copy import copy
from unittest.mock import AsyncMock

import httpx
import pytest
from test_storage_pooled_v9 import private_database as private_database

from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.model import Usage, usage
from echoagent.service import Service
from echoagent.video import analysis, index
from echoagent.video.bridge import digest, video
from echoagent.video.flights import AnalysisDispatch, VideoAnalysisFlights


class LocalProvider:
    """No network. Block after the caller has written its dispatch fence."""

    def __init__(self):
        self.calls = []
        self.release = asyncio.Event()
        self.entered = asyncio.Event()
        self.failure = None

    async def __call__(self, request):
        self.calls.append(request.url.path)
        self.entered.set()
        await self.release.wait()
        if self.failure:
            raise self.failure
        if request.url.path == "/audio/transcriptions":
            return httpx.Response(200, json={"text": "对白"})
        assert request.url.path == "/chat/completions"
        message = {"content": json.dumps(dict(summary="图像", moments=[]))}
        return httpx.Response(200, json=dict(choices=[dict(message=message)]))


def media_adapter(svc, p, *, audio=False):
    v = video(svc)
    source = v._demo_source(p, "1001")
    v.demo = False
    v.endpoint = "https://offline.invalid"
    v.key = "offline"
    v.asr = "audio" if audio else ""
    v.model = "vision"
    v.parallel = False
    v.source = AsyncMock(return_value=source)

    async def sample(actor, asset, start, end, maximum):
        assert actor == p and asset == source
        encoded = ""
        if audio:
            data = io.BytesIO()
            with wave.open(data, "wb") as w:
                w.setparams((1, 2, 16000, 0, "NONE", ""))
                w.writeframes(b"\x01\x00" * ((end - start) * 16))
            encoded = base64.b64encode(data.getvalue()).decode()
        return dict(
            source=source,
            startMs=start,
            endMs=end,
            audioBase64=encoded,
            frames=[dict(atMs=start, jpegBase64="/9g=")],
        )

    v.sample = AsyncMock(side_effect=sample)
    return v


@asynccontextmanager
async def services(monkeypatch, url=Settings.database, *, audio=False):
    provider = LocalProvider()
    pooled = url != Settings.database
    settings = Settings(
        database=url,
        storage_normalized=True,
        worker_leases=True,
        storage_pooled=pooled,
        process_role="api" if pooled else "all",
    )
    a = Service(settings, transport=httpx.MockTransport(provider))
    if pooled:
        await a.start()
        b = Service(settings, transport=httpx.MockTransport(provider))
    else:
        # One SQLite connection and two independent local flight registries.
        # Production never enables cross-process elections for SQLite.
        await a.store.start()
        b = copy(a)
        monkeypatch.setattr(VideoAnalysisFlights, "shared", True)
    try:
        if pooled:
            await b.start()
            assert a.store.member.connection_id != b.store.member.connection_id
            assert a.leases.holder != b.leases.holder
        p = await a.bridge.principal("demo")
        v, w = (media_adapter(s, p, audio=audio) for s in (a, b))
        assert v.analysis_flights is not w.analysis_flights
        assert v.analysis_flights.shared and w.analysis_flights.shared
        yield a, b, p, provider
    finally:
        provider.release.set()
        if pooled:
            await b.close()
        await a.close()


async def run(svc, p, **kwargs):
    return await analysis.analyze(svc, p, "1001", 0, 2000, **kwargs)


async def contention(a, b, p, provider, monkeypatch, *, interrupt=False):
    pending = asyncio.Event()
    original = b.leases.claim

    async def tracked(*args, **kwargs):
        lease = await original(*args, **kwargs)
        if not lease:
            pending.set()
        return lease

    with monkeypatch.context() as m:
        m.setattr(b.leases, "claim", tracked)
        leader = asyncio.create_task(run(a, p))
        await asyncio.wait_for(provider.entered.wait(), 5)
        follower = asyncio.create_task(run(b, p))
        try:
            await asyncio.wait_for(pending.wait(), 5)
            records = await b.store.scan(p.owner, "video_dispatch")
            assert list(records.values()) == [dict(state="DISPATCHING", fenceToken=1, modalities=["VISUAL"])]
            if interrupt:
                next(iter(video(a).flights.values())).cancel()
                await asyncio.gather(leader, return_exceptions=True)
        finally:
            provider.release.set()
        first, second = await asyncio.wait_for(asyncio.gather(leader, follower, return_exceptions=True), 5)
        assert len(provider.calls) == 1 and not video(b).sample.await_count
        if interrupt:
            assert isinstance(first, asyncio.CancelledError)
            assert (
                isinstance(second, AgentError)
                and second.code == "OPERATION_RESULT_UNKNOWN"
                and second.status == 409
            )
            assert await b.store.scan(p.owner, "video_dispatch") == records
        else:
            assert isinstance(first, dict) and first == second and first is not second
            assert not await b.store.scan(p.owner, "video_dispatch")
            assert len(await b.store.scan(p.owner, "video_cache")) == 1
            first["summary"] = "edited"
            assert await run(b, p) == second


async def test_shared_leader_and_commit_visibility(private_database, monkeypatch):
    async with services(monkeypatch, private_database) as (a, b, p, provider):
        await contention(a, b, p, provider, monkeypatch)
        await index_interrupted(a, b, p, monkeypatch, "none")
        assert len(provider.calls) == 2


async def test_cancelled_paid_leader_is_never_repeated(private_database, monkeypatch):
    async with services(monkeypatch, private_database) as (a, b, p, provider):
        await contention(a, b, p, provider, monkeypatch, interrupt=True)
        with pytest.raises(AgentError, match="OPERATION_RESULT_UNKNOWN"):
            await run(b, p)
        assert len(provider.calls) == 1
    if private_database != Settings.database:
        await killed_after_dispatch(private_database, monkeypatch)


async def test_normalized_single_writer_does_not_reopen_a_pooled_dispatch():
    provider = LocalProvider()
    provider.release.set()
    svc = Service(Settings(storage_normalized=True), transport=httpx.MockTransport(provider))
    await svc.store.start()
    try:
        p = await svc.bridge.principal("demo")
        v = media_adapter(svc, p)
        assert not v.analysis_flights.shared
        source = await v.source(p, "1001")
        key = analysis.materials.cache_id(v, p, source, 0, 2000)
        pending = dict(state="DISPATCHING", fenceToken=3, modalities=["VISUAL"])
        await svc.store.put(p.owner, "video_dispatch", key, pending)
        with pytest.raises(AgentError, match="OPERATION_RESULT_UNKNOWN"):
            await run(svc, p)
        v.sample.assert_not_awaited()
        assert not provider.calls
        assert await run(svc, p, refresh=True) == await run(svc, p)
        assert len(provider.calls) == 1
    finally:
        await svc.close()


def process_owner(url, entered):
    """Separate process owns a real DB lease. Its only transport is local."""

    async def block():
        provider = LocalProvider()
        svc = Service(
            Settings(
                database=url,
                storage_normalized=True,
                storage_pooled=True,
                worker_leases=True,
                process_role="api",
            ),
            transport=httpx.MockTransport(provider),
        )
        await svc.start()
        p = await svc.bridge.principal("demo")
        media_adapter(svc, p)
        task = asyncio.create_task(analysis.analyze(svc, p, "1001", 0, 3000))
        await asyncio.wait_for(provider.entered.wait(), 10)
        entered.set()
        await task

    asyncio.run(block())


async def killed_after_dispatch(url, monkeypatch):
    ctx = multiprocessing.get_context("spawn")
    entered = ctx.Event()
    owner = ctx.Process(target=process_owner, args=(url, entered), daemon=True)
    owner.start()
    try:
        assert await asyncio.to_thread(entered.wait, 45)
    finally:
        if owner.is_alive():
            owner.kill()
        await asyncio.to_thread(owner.join, 10)
        assert not owner.is_alive()
        owner.close()
    # A fresh pool prunes the crashed membership. The dispatch fence must
    # survive both the process loss and expiration of its DB-clock lease.
    async with services(monkeypatch, url) as (a, _, p, provider):
        provider.release.set()
        async with asyncio.timeout(15):
            with pytest.raises(AgentError, match="OPERATION_RESULT_UNKNOWN"):
                await analysis.analyze(a, p, "1001", 0, 3000)
        assert not provider.calls
        video(a).sample.assert_not_awaited()


@pytest.mark.parametrize("fault", ["owner", "version", "model", "caller"])
async def test_joiner_checks_its_own_authorization_and_revision(monkeypatch, fault):
    async with services(monkeypatch) as (a, b, p, provider):
        leader = asyncio.create_task(run(a, p))
        await asyncio.wait_for(provider.entered.wait(), 3)
        follower = asyncio.create_task(run(b, p))
        v = video(b)
        async with asyncio.timeout(3):
            while not v.flights:
                await asyncio.sleep(0.001)
        if fault == "owner":
            v.source.side_effect = AgentError("FORBIDDEN", 403)
        elif fault == "version":
            v.source.return_value = {**v.source.return_value, "sourceVersion": "f" * 64}
        elif fault == "model":
            v.model = "other"
        else:
            follower.cancel()
        provider.release.set()
        good, bad = await asyncio.gather(leader, follower, return_exceptions=True)
        assert isinstance(good, dict) and len(provider.calls) == 1
        if fault == "caller":
            assert isinstance(bad, asyncio.CancelledError)
        else:
            assert isinstance(bad, AgentError)
            assert (
                bad.code
                == {
                    "owner": "FORBIDDEN",
                    "version": "VIDEO_VERSION_CHANGED",
                    "model": "MODEL_REVISION_UNAVAILABLE",
                }[fault]
            )
        v.sample.assert_not_awaited()


@pytest.mark.parametrize("parallel", [False, True])
async def test_one_receipt_for_both_modalities_and_one_budget(monkeypatch, parallel):
    async with services(monkeypatch, audio=True) as (a, b, p, provider):
        video(a).parallel = video(b).parallel = parallel

        async def metered(svc):
            meter = Usage()
            usage.set(meter)
            return await run(svc, p), meter

        leader = asyncio.create_task(metered(a))
        await asyncio.wait_for(provider.entered.wait(), 3)
        follower = asyncio.create_task(metered(b))
        if parallel:
            async with asyncio.timeout(3):
                while len(provider.calls) < 2:
                    await asyncio.sleep(0.001)
        marker = next(iter((await b.store.scan(p.owner, "video_dispatch")).values()))
        assert sorted(marker["modalities"]) == (["AUDIO", "VISUAL"] if parallel else ["AUDIO"])
        provider.release.set()
        (first, paid), (second, free) = await asyncio.gather(leader, follower)
        assert first == second and first["transcript"] == "对白"
        assert sorted(provider.calls) == ["/audio/transcriptions", "/chat/completions"]
        assert paid.calls == 2 and free.calls == free.tokens == 0
        assert not await a.store.scan(p.owner, "video_dispatch")


@pytest.mark.parametrize("fault", ["cancel", "budget", "sample"])
async def test_pre_dispatch_failures_do_not_strand_a_reservation(monkeypatch, fault):
    async with services(monkeypatch) as (a, b, p, provider):
        v = video(a)
        if fault == "cancel":
            entered = asyncio.Event()

            async def pause(*args):
                entered.set()
                await asyncio.Event().wait()

            v.sample.side_effect = pause
            task = asyncio.create_task(run(a, p))
            await asyncio.wait_for(entered.wait(), 3)
            next(iter(v.flights.values())).cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            if fault == "sample":
                v.sample.side_effect = AgentError("VIDEO_CONTENT_UNAVAILABLE", 503)
            token = usage.set(Usage(calls=16))
            try:
                with pytest.raises(AgentError) as err:
                    await run(a, p)
                assert err.value.code == (
                    "MODEL_CALL_BUDGET_EXCEEDED" if fault == "budget" else "VIDEO_CONTENT_UNAVAILABLE"
                )
            finally:
                usage.reset(token)
        assert not await b.store.scan(p.owner, "video_dispatch") and not provider.calls
        provider.release.set()
        assert (await run(b, p))["summary"] == "图像" and len(provider.calls) == 1


@pytest.mark.parametrize("error", [httpx.ReadTimeout("timeout"), httpx.ReadError("closed")])
async def test_transport_error_only_explicit_refresh_can_dispatch_again(monkeypatch, error):
    async with services(monkeypatch) as (a, b, p, provider):
        provider.failure = error
        provider.release.set()
        for svc in (a, b):
            with pytest.raises(AgentError, match="OPERATION_RESULT_UNKNOWN"):
                await run(svc, p)
        assert len(provider.calls) == 1
        provider.failure = None
        assert await run(b, p, refresh=True) == await run(a, p)
        assert len(provider.calls) == 2


async def test_replaced_lease_refuses_both_new_dispatch_and_late_commit(monkeypatch):
    async with services(monkeypatch) as (a, b, p, provider):
        t = [100.0]
        a.leases.clock = lambda: t[0]
        old = await a.leases.claim(p.owner, "video-analysis", "key", "a", 1)
        dispatch = AnalysisDispatch(a, old)
        await dispatch.reserve("AUDIO")
        t[0] += 2
        current = await b.leases.claim(p.owner, "video-analysis", "key", "b", 1)
        assert current.fence_token > old.fence_token
        with pytest.raises(AgentError, match="STALE_WORKER_LEASE"):
            await dispatch.reserve("VISUAL")
        with pytest.raises(AgentError, match="STALE_WORKER_LEASE"):
            await dispatch.publish(None, {})
        with pytest.raises(AgentError, match="OPERATION_RESULT_UNKNOWN"):
            await AnalysisDispatch(b, current).preflight()
        assert not await b.store.scan(p.owner, "video_cache") and not provider.calls


async def index_interrupted(a, b, p, monkeypatch, fault):
    # Simulate loss of the index worker immediately after publishing a chunk
    # but before completing the progress checkpoint.
    v, w = video(a), video(b)
    key = p.owner, "video_index", "1001"
    monkeypatch.setattr(index, "schedule", lambda *args: None)
    job = await index.index(a, p, "1001", "POST")
    jid = job["jobId"]

    async def interrupted(*args):
        await analysis.analyze(*args)
        raise asyncio.CancelledError

    monkeypatch.setattr(index, "analyze", interrupted)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.create_task(index.claim_index(v, key, jid, p))
    pending = await b.store.get(*index.QUEUE, jid)
    cache = (p.owner, "video_cache", pending["analysisKey"])
    row = await b.store.get(*cache)
    assert pending["reserved"] and pending["analysisDigest"] == row["digest"]
    if fault == "edited":
        row["facts"]["summary"] = "replacement"
        row["digest"] = digest(row["facts"])
        await b.store.put(*cache, row)
    elif fault == "model":
        w.model = "other"
    elif fault == "missing":
        await b.store.delete(*cache)
    elif fault == "source":
        w.source.return_value = {**w.source.return_value, "sourceVersion": "a" * 64}
    elif fault == "owner":
        w.source.side_effect = AgentError("FORBIDDEN", 403)
    elif fault == "marker":
        pending.pop("analysisDigest")
        await b.store.put(*index.QUEUE, jid, pending)
    elif fault in ("racing-cache", "racing-marker"):

        async def during_recheck(*args):
            if w.source.await_count == 2:
                if fault == "racing-cache":
                    await b.store.delete(*cache)
                else:
                    await b.store.put(*index.QUEUE, jid, dict(pending, analysisDigest="a" * 64))
            return w.source.return_value

        w.source.side_effect = during_recheck
    monkeypatch.setattr(index, "analyze", AsyncMock(side_effect=AssertionError("unexpected dispatch")))
    await asyncio.create_task(index.claim_index(w, key, jid, p))
    index.analyze.assert_not_awaited()
    result = await b.store.get(*key)
    if fault == "none":
        assert result["status"] == "READY" and result["completed"] == 1
        assert result["chunks"][0]["text"] == row["facts"]["summary"]
    else:
        assert result["status"] == "FAILED"
        assert result["errorCode"] == {"owner": "FORBIDDEN", "source": "VIDEO_VERSION_CHANGED"}.get(
            fault, "OPERATION_RESULT_UNKNOWN"
        )
    assert await b.store.get(*index.QUEUE, jid) is None


@pytest.mark.parametrize(
    "fault", ["edited", "model", "missing", "source", "owner", "marker", "racing-cache", "racing-marker"]
)
async def test_index_recovery_must_match_bound_publication(monkeypatch, fault):
    async with services(monkeypatch) as (a, b, p, provider):
        provider.release.set()
        await index_interrupted(a, b, p, monkeypatch, fault)
        assert len(provider.calls) == 1
