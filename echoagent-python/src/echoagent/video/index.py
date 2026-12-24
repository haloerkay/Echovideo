"""User-scoped, bounded indexing. Every write is fenced by the previous complete document."""

import asyncio
from datetime import datetime, timedelta
from uuid import uuid4

from ..contracts import AgentError
from ..model import usage
from .analysis import IndexUsage, analyze
from .bridge import changed, check, now, video, window

ACTIVE = {"QUEUED", "RUNNING"}


def state(doc, status, chunks=(), error=None):
    return {
        **doc,
        "status": status,
        "completed": len(chunks),
        "chunks": list(chunks),
        "updatedAt": now().isoformat(),
        "errorCode": error,
    }


async def index(svc, p, vid, action):
    v = video(svc)
    key = p.owner, "video_index", vid
    if action == "DELETE":
        await svc.bridge.require(p, vid, readable=True)
        async with svc.store.transaction() as tx:
            job = await tx.get(*key)
            if not job:
                return {"status": "NOT_INDEXED"}
            cancelled = state(job, "CANCELLED")
            await tx.put(*key, cancelled)
            return cancelled
    try:
        source = await v.source(p, vid)
    except AgentError as err:
        if err.code in ("FORBIDDEN", "VIDEO_NOT_FOUND"):
            async with svc.store.transaction() as tx:
                if old := await tx.get(*key):
                    await tx.put(*key, state(old, "REVOKED"))
        raise
    async with svc.store.transaction() as tx:
        job = await tx.get(*key)
        if job:
            if any(job[k] != source[k] for k in ("durationMs", "sourceVersion")):
                job = state(job, "STALE")
                await tx.put(*key, job)
            elif job["status"] in ACTIVE and (
                datetime.fromisoformat(job["deadline"]) < now()
                or datetime.fromisoformat(job["updatedAt"]) < now() - timedelta(seconds=120)
            ):
                job = state(job, "FAILED", error="INDEX_INTERRUPTED")
                await tx.put(*key, job)
            if job["status"] in ACTIVE | {"READY"}:
                return job
        if action == "GET":
            return job or {"status": "NOT_INDEXED", "chunks": []}
        v.require_models()
        check(
            len(v.index_users) < 18 and list(v.index_users.values()).count(p.owner) < 2,
            "CAPACITY_EXCEEDED",
            429,
        )
        job = state(
            {
                **source,
                "jobId": str(uuid4()),
                "deadline": (now() + timedelta(minutes=30)).isoformat(),
                "total": (source["durationMs"] + 119999) // 120000,
            },
            "QUEUED",
        )
        await tx.put(*key, job)
    v.index_users[job["jobId"]] = p.owner
    svc.spawn(_worker(v, p, key, job))
    return job


async def _worker(v, p, key, job):
    store = v.svc.store

    async def update(status, chunks=(), error=None):
        nonlocal job
        async with store.transaction() as tx:
            check(await tx.get(*key) == job, "INDEX_CONFLICT", 409)
            job = state(job, status, chunks, error)
            await tx.put(*key, job)

    async def run():
        async with v.workers:
            usage.set(IndexUsage())
            await update("RUNNING")
            for i in range(job["total"]):
                start = i * 120000
                end = min(start + 120000, job["durationMs"])
                for attempt in range(2):
                    try:
                        facts = await analyze(v.svc, p, key[2], start, end, job["sourceVersion"])
                        break
                    except AgentError as e:
                        if attempt or e.code not in (
                            "VIDEO_CONTENT_UNAVAILABLE",
                            "VIDEO_MODEL_UNAVAILABLE",
                            "VIDEO_MODEL_TIMEOUT",
                        ):
                            raise
                chunk = {
                    "ordinal": i,
                    **window(start, end),
                    "text": facts["summary"],
                    **{k: facts[k] for k in ("transcript", "coverage", "sampledAtMs")},
                }
                await update("RUNNING", job["chunks"] + [chunk])
            latest = await v.source(p, key[2])
            changed(all(job[k] == latest[k] for k in ("durationMs", "sourceVersion")))
            await update("READY", job["chunks"])

    async def heartbeat():
        while True:
            await asyncio.sleep(10)
            # Include waiting jobs, without racing a completed or cancelled generation.
            async with store.transaction() as tx:
                current = await tx.get(*key)
                if current != job or current["status"] not in ACTIVE:
                    return
                job["updatedAt"] = now().isoformat()
                await tx.put(*key, job)

    pulse = asyncio.create_task(heartbeat())
    try:
        async with asyncio.timeout(1800):
            await run()
    except (Exception, asyncio.CancelledError) as e:
        code = e.code if isinstance(e, AgentError) else "INDEX_INTERRUPTED"
        await store.replace(*key, job, state(job, "FAILED", error=code))
        if isinstance(e, asyncio.CancelledError):
            raise
    finally:
        pulse.cancel()
        await asyncio.gather(pulse, return_exceptions=True)
        v.index_users.pop(job["jobId"], None)
