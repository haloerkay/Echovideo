"""User-scoped, bounded indexing. Every write is fenced by the previous complete document."""

import asyncio
from datetime import datetime, timedelta
from uuid import uuid4

from ..contracts import AgentError
from ..model import usage
from . import materials
from .analysis import IndexUsage, analyze
from .bridge import changed, check, now, video, window

ACTIVE = {"QUEUED", "RUNNING"}
QUEUE = ("_", "video_index_pending")


async def _forget(tx, owner, jid):
    await tx.delete(*QUEUE, jid)
    await tx.delete(owner, "worker_routes", jid)


def state(doc, status, chunks=(), error=None):
    return {
        **doc,
        "status": status,
        "completed": len(chunks),
        "chunks": list(chunks),
        "updatedAt": now().isoformat(),
        "errorCode": error,
    }


def interrupt(v, job):
    if task := v.index_tasks.get(job.get("jobId")):
        task.cancel()


async def index(svc, p, vid, action):
    v = video(svc)
    key = p.owner, "video_index", vid
    if action == "DELETE":
        await svc.bridge.require(p, vid, readable=True)
        async with svc.store.transaction() as tx:
            job = await tx.get(*key)
            if not job:
                return {"status": "NOT_INDEXED"}
            interrupt(v, job)
            cancelled = state(job, "CANCELLED")
            await tx.put(*key, cancelled)
            if svc.leases.enabled:
                await _forget(tx, p.owner, job["jobId"])
            return cancelled
    try:
        source = await v.source(p, vid)
    except AgentError as err:
        if err.code in ("FORBIDDEN", "VIDEO_NOT_FOUND"):
            async with svc.store.transaction() as tx:
                if old := await tx.get(*key):
                    await tx.put(*key, state(old, "REVOKED"))
                    if svc.leases.enabled:
                        await _forget(tx, p.owner, old["jobId"])
                    interrupt(v, old)
        raise
    async with v.index_admission:
        return await request_index(v, p, key, action, source)


async def request_index(v, p, key, action, source):
    svc = v.svc
    async with svc.store.transaction() as tx:
        job = await tx.get(*key)
        if job:
            if any(job[k] != source[k] for k in ("durationMs", "sourceVersion")):
                interrupt(v, job)
                job = state(job, "STALE")
                await tx.put(*key, job)
            elif job["status"] in ACTIVE and (
                datetime.fromisoformat(job["deadline"]) < now()
                or not svc.leases.enabled
                and datetime.fromisoformat(job["updatedAt"]) < now() - timedelta(seconds=120)
            ):
                interrupt(v, job)
                marker = await tx.get(*QUEUE, job["jobId"]) if svc.leases.enabled else None
                interrupted = (
                    "OPERATION_RESULT_UNKNOWN" if marker and marker["reserved"] else "INDEX_INTERRUPTED"
                )
                job = state(job, "FAILED", error=interrupted)
                await tx.put(*key, job)
            if job["status"] in ACTIVE | {"READY"}:
                return job
            if svc.leases.enabled:
                await _forget(tx, p.owner, job["jobId"])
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
        if svc.leases.enabled:
            jid = job["jobId"]
            owners = await tx.queue_owners(*QUEUE, 18)
            check(
                len(owners) < 18 and owners.count(p.owner) < 2,
                "CAPACITY_EXCEEDED",
                429,
            )
            await tx.put(*QUEUE, jid, dict(owner=p.owner, video=key[2], reserved=False))
            if svc.grants:
                await svc.grants.issue(tx, p, "index", jid, job["deadline"])
            if svc.settings.process_role == "api":
                return job
    schedule(v, p, key, job)
    return job


def schedule(v, p, key, job):
    svc = v.svc
    v.index_users[job["jobId"]] = p.owner
    jid = job["jobId"]
    if jid in v.index_tasks:
        return
    task = svc.spawn(claim_index(v, key, jid, p) if svc.leases.enabled else _worker(v, p, key, job))
    v.index_tasks[jid] = task

    def release(_):
        v.index_tasks.pop(jid, None)
        v.index_users.pop(jid, None)

    task.add_done_callback(release)


async def poll_indexes(svc):
    v = video(svc)
    for jid, record in (await svc.store.due(*QUEUE, limit=18, rotate=True)).items():
        if len(v.index_tasks) >= 18:
            return
        owner = record["owner"]
        if jid in v.index_tasks or list(v.index_users.values()).count(owner) >= 2:
            continue
        task = svc.spawn(claim_index(v, (owner, "video_index", record["video"]), jid))
        v.index_users[jid] = owner
        v.index_tasks[jid] = task

        def release(_, job_id=jid):
            v.index_tasks.pop(job_id, None)
            v.index_users.pop(job_id, None)

        task.add_done_callback(release)


async def claim_index(v, key, jid, p=None):
    from ..worker_runtime import principal

    svc = v.svc
    async with svc.leases.hold(key[0], "index", jid) as lease:
        if not lease:
            return
        async with svc.store.transaction() as tx:
            job = await tx.get(*key)
            info = await tx.get(*QUEUE, jid)
            if not info or not job or job["jobId"] != jid or job["status"] not in ACTIVE:
                await _forget(tx, key[0], jid)
                return
            if info["reserved"] and not (v.analysis_flights.shared and info.get("analysisKey")):
                await tx.put(*key, state(job, "FAILED", error="OPERATION_RESULT_UNKNOWN"))
                await _forget(tx, key[0], jid)
                return
        try:
            p = p or await principal(svc, lease)
            check(p.owner == key[0], "FORBIDDEN", 403)
            source = await v.source(p, key[2])
            changed(all(job[k] == source[k] for k in ("sourceVersion", "durationMs")))
            await _worker(v, p, key, job, recovery=info if info["reserved"] else None)
        except AgentError as exc:
            await svc.store.replace(*key, job, state(job, "FAILED", error=exc.code))
        async with svc.store.transaction() as tx:
            current = await tx.get(*key)
            if not current or current["jobId"] != jid or current["status"] not in ACTIVE:
                await _forget(tx, key[0], jid)


def _chunk(i, start, end, facts):
    return {
        "ordinal": i,
        **window(start, end),
        "text": facts["summary"],
        **{k: facts[k] for k in ("transcript", "coverage", "sampledAtMs")},
    }


async def bind_publication(tx, claim, key, digest):
    """Bind exactly this publication to the pending chunk, in the cache write transaction."""
    info = await tx.get(*QUEUE, claim.job_id)
    check(
        info and info["owner"] == claim.owner and info["reserved"] and info.get("analysisKey") == key,
        "INDEX_CONFLICT",
        409,
    )
    await tx.put(*QUEUE, claim.job_id, dict(info, analysisDigest=digest))


async def _recover_chunk(tx, v, p, source, job, info):
    """The cache can commit before index progress. Never infer again to close that gap."""
    missing = "OPERATION_RESULT_UNKNOWN"
    i = len(job["chunks"])
    start, end = i * 120000, min((i + 1) * 120000, source["durationMs"])
    key = materials.cache_id(v, p, source, start, end)
    check(
        job["videoId"] == source["videoId"]
        and job["completed"] == i < job["total"]
        and job["total"] == (source["durationMs"] + 119999) // 120000
        and start < end
        and key == info["analysisKey"],
        missing,
        409,
    )
    row = await tx.get(p.owner, "video_cache", key)
    check(
        materials.valid(row, key, source, start, end, v.model)
        and row["digest"] == info.get("analysisDigest"),
        missing,
        409,
    )
    check(materials.cache_id(v, p, source, start, end) == key, missing, 409)
    return _chunk(i, start, end, row["facts"])


async def _worker(v, p, key, job, *, recovery=None):
    store = v.svc.store

    async def update(status, chunks=(), error=None, *, reserve=False, resume_source=None):
        nonlocal job
        async with store.transaction() as tx:
            check(await tx.get(*key) == job, "INDEX_CONFLICT", 409)
            if v.svc.leases.enabled:
                marker = await tx.get(*QUEUE, job["jobId"])
                check(
                    marker and marker["owner"] == p.owner and marker["video"] == key[2], "INDEX_CONFLICT", 409
                )
                if resume_source is not None:
                    # Recheck both the pending binding and actual publication
                    # under the same lock as progress, after fresh authorization.
                    check(marker == recovery, "OPERATION_RESULT_UNKNOWN", 409)
                    chunk = await _recover_chunk(tx, v, p, resume_source, job, marker)
                    chunks = [*chunks, chunk]
                marker["reserved"] = reserve
                marker.pop("analysisKey", None)
                marker.pop("analysisDigest", None)
                if reserve and v.analysis_flights.shared:
                    source = {k: job[k] for k in ("videoId", "sourceVersion", "durationMs")}
                    start = len(chunks) * 120000
                    end = min(start + 120000, job["durationMs"])
                    cache_key = materials.cache_id(v, p, source, start, end)
                    marker["analysisKey"] = cache_key
                    prior = await tx.get(p.owner, "video_cache", cache_key)
                    if materials.valid(prior, cache_key, source, start, end, v.model):
                        marker["analysisDigest"] = prior["digest"]
                await tx.put(*QUEUE, job["jobId"], marker)
            job = state(job, status, chunks, error)
            await tx.put(*key, job)

    async def run():
        async with v.workers:
            usage.set(IndexUsage())
            source = None
            if recovery:
                source = await v.source(p, key[2])
                changed(all(job[k] == source[k] for k in ("videoId", "durationMs", "sourceVersion")))
            await update("RUNNING", job["chunks"], resume_source=source)
            for i in range(len(job["chunks"]), job["total"]):
                start = i * 120000
                end = min(start + 120000, job["durationMs"])
                if v.svc.leases.enabled:
                    await update("RUNNING", job["chunks"], reserve=True)
                for attempt in range(2):
                    try:
                        facts = await analyze(v.svc, p, key[2], start, end, job["sourceVersion"])
                        break
                    except AgentError as e:
                        if (
                            v.svc.leases.enabled
                            or attempt
                            or e.code
                            not in (
                                "VIDEO_CONTENT_UNAVAILABLE",
                                "VIDEO_MODEL_UNAVAILABLE",
                                "VIDEO_MODEL_TIMEOUT",
                            )
                        ):
                            raise
                chunk = _chunk(i, start, end, facts)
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
        async with asyncio.timeout(max(0, (datetime.fromisoformat(job["deadline"]) - now()).total_seconds())):
            await run()
    except (Exception, asyncio.CancelledError) as e:
        code = e.code if isinstance(e, AgentError) else "INDEX_INTERRUPTED"
        if v.svc.leases.enabled and (await store.get(*QUEUE, job["jobId"]) or {}).get("reserved"):
            if code not in {"VIDEO_VERSION_CHANGED", "FORBIDDEN"}:
                code = "OPERATION_RESULT_UNKNOWN"
        if isinstance(e, asyncio.CancelledError):
            if not v.svc.leases.enabled:
                await store.replace(*key, job, state(job, "CANCELLED"))
        else:
            if code == "VIDEO_VERSION_CHANGED":
                code = "INDEX_SOURCE_CHANGED"
            await store.replace(*key, job, state(job, "FAILED", error=code))
        if isinstance(e, asyncio.CancelledError):
            raise
    finally:
        pulse.cancel()
        await asyncio.gather(pulse, return_exceptions=True)
        v.index_users.pop(job["jobId"], None)
