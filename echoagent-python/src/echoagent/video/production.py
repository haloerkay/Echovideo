"""Explicitly admitted transcript work. Only the business grant survives a restart."""

import asyncio
from datetime import datetime, timedelta
from uuid import UUID

from ..contracts import AgentError
from .analysis import processing_transcript
from .bridge import changed, check, digest, now, video
from .transcripts import checked_clip, namespace, receipt

WORK = ("video-workers", "transcription")
ACTIVE = ("video-workers", "transcription_active")
BINDING = ("video-workers", "transcription_request")
UNITS = ("video-workers", "transcription_unit")
TRANSIENT = {
    "CONTENT_AUTHORITY_UNAVAILABLE",
    "BUSINESS_UNAVAILABLE",
    "VIDEO_MODEL_UNAVAILABLE",
    "VIDEO_TRANSCRIPTION_FAILED",
    "VIDEO_CONTENT_UNAVAILABLE",
}
REVOKED = {"FORBIDDEN", "CONTENT_GRANT_EXPIRED", "CONTENT_GRANT_REVOKED", "VIDEO_VERSION_CHANGED"}


async def admit_transcript(svc, p, vid, *, request_id: UUID, source_version, start, end, anchor):
    """Queue one already watched unit. Returns the canonical job id, never a read grant."""
    return await submit(
        svc,
        p,
        vid,
        request_id=request_id,
        source_version=source_version,
        start=start,
        end=end,
        anchor=anchor,
        wait=False,
    )


def active(v):
    return {"revision": revision(v), "queuedAt": now().isoformat()}


def revision(v):
    return digest([v.stage, v.demo, v.endpoint, v.asr, v.asr_region])


async def submit(svc, p, vid, *, request_id, source_version, start, end, anchor, wait):
    v = video(svc)
    check(wait or v.transcript_worker, "VIDEO_CONTENT_UNAVAILABLE", 503)
    identity = await v.identity(p, vid)
    changed(identity["asset"]["sourceVersion"] == source_version)
    check(
        isinstance(request_id, UUID)
        and all(type(n) is int for n in (start, end, anchor))
        and 0 <= start < end <= anchor <= identity["durationMs"]
        and end - start <= 30000,
        "INVALID_REQUEST",
    )
    v.require_models(vision=False, audio=True, processing=True)
    request = str(request_id)
    unit = digest([identity, start, end, v.stage])
    binding = digest([p.owner, identity, start, end, anchor, v.stage])
    # Bind the caller before asking the authority for an idempotent grant. Multiple
    # authorized viewers can subscribe to the same public media unit, never to a bearer.
    async with svc.store.transaction() as tx:
        prior = await tx.get(*BINDING, request) or await tx.get(*WORK, request)
        check(not prior or prior["binding"] == binding, "IDEMPOTENCY_CONFLICT", 409)
        await tx.put(*BINDING, request, {"binding": binding})
        existing = await tx.get(*UNITS, unit)
        job = existing["job"] if existing else request
        old = await tx.get(*WORK, job)
        check(not existing or old, "CONTENT_RESULT_UNAVAILABLE", 503)
    if not old:
        grant = await v.grant(identity, request_id=request)
        await v.checkpoint(grant, "ADMISSION")
        async with svc.store.transaction() as tx:
            existing = await tx.get(*UNITS, unit)
            job = existing["job"] if existing else request
            old = await tx.get(*WORK, job)
            check(not existing or old, "CONTENT_RESULT_UNAVAILABLE", 503)
            if not old:
                old = {
                    "status": "QUEUED",
                    "binding": binding,
                    "identity": identity,
                    "grant": grant,
                    "start": start,
                    "end": end,
                    "revision": revision(v),
                    "stage": v.stage,
                    "attempts": 0,
                    "maxAttempts": 2,
                    "fence": 0,
                    "staged": None,
                    "leaseUntil": now().isoformat(),
                    "deadline": grant["expiresAt"],
                }
                await tx.put(*WORK, job, old)
                await tx.put(*UNITS, unit, {"job": job})
                await tx.put(*ACTIVE, job, active(v))
    if old["status"] == "SUCCEEDED":
        return job
    check(old["status"] != "UNKNOWN", "OPERATION_RESULT_UNKNOWN", 409)
    check(old["status"] != "REVOKED", "FORBIDDEN", 403)
    check(isinstance(old.get("grant"), dict), "CONTENT_RESULT_UNAVAILABLE", 503)
    check(old["revision"] == revision(v), "MODEL_REVISION_UNAVAILABLE", 409)
    # Only the original, authenticated binding can refresh an unclaimed grant.
    # Polling, a different viewer, or a dispatched request cannot renew one.
    unclaimed = (
        old["status"] in ("QUEUED", "EXPIRED")
        and old["attempts"] == 0
        and not old.get("dispatched")
        and not old.get("staged")
        and datetime.fromisoformat(old["deadline"]) <= now() + timedelta(seconds=30)
    )
    retryable = wait and old["status"] in ("EXPIRED", "FAILED") and not old.get("dispatched")
    if request == job and prior and old["binding"] == binding and (unclaimed or retryable):
        changed(old["identity"] == identity and old["grant"]["asset"] == identity["asset"])
        if datetime.fromisoformat(old["grant"]["expiresAt"]) > now():
            # Distinguish a live but short grant from a revoked one.
            await v.checkpoint(old["grant"], "ADMISSION")
        check(old["attempts"] < 10, "CONTENT_RETRY_BUDGET_EXHAUSTED")
        grant = await v.grant(identity)
        await v.checkpoint(grant, "ADMISSION")
        changed(await v.identity(p, vid) == identity and grant["asset"] == identity["asset"])
        retry = {
            **old,
            "grant": grant,
            "deadline": grant["expiresAt"],
            "leaseUntil": now().isoformat(),
            "maxAttempts": min(10, old["attempts"] + 2),
            "status": "QUEUED",
            "errorCode": None,
            "fence": old["fence"] + 1,
        }
        async with svc.store.transaction() as tx:
            check(await tx.get(*WORK, job) == old, "STORAGE_FENCED", 409)
            await tx.put(*WORK, job, retry)
            await tx.put(*ACTIVE, job, active(v))
    if wait:
        async with v.transcriber:
            state = await svc.store.get(*WORK, job)
            if state["status"] != "SUCCEEDED":
                await process(v, job, state)
    else:
        v.wake_transcriber.set()
    return job


async def finish(v, job, state, status, error=None):
    async with v.svc.store.transaction() as tx:
        if await tx.get(*WORK, job) != state:
            return False
        if status == "SUCCEEDED":
            check(now() < datetime.fromisoformat(state["leaseUntil"]), "STORAGE_FENCED", 409)
            await tx.put(*namespace(v, state["identity"]), job, state["staged"])
        updated = {**state, "status": status, "errorCode": error}
        if status == "RETRY_WAIT":
            updated["leaseUntil"] = (now() + timedelta(seconds=30)).isoformat()
        else:
            if status in ("SUCCEEDED", "REVOKED"):
                updated["staged"] = None
            await tx.delete(*ACTIVE, job)
        await tx.put(*WORK, job, updated)
    return True


async def process(v, job, old):
    """A single worker owns this fence. Renew only while the grant is still valid."""
    check(
        old["status"] in ("QUEUED", "RETRY_WAIT", "RUNNING"),
        old.get("errorCode") or "CONTENT_PROCESSING_FAILED",
    )
    check(datetime.fromisoformat(old["leaseUntil"]) <= now(), "CONTENT_QUERY_BUSY", 429)
    # A dead worker cannot prove a dispatched request was never billed.
    # Staged receipts can be committed safely. Never repeat an unknown call.
    if not old.get("staged") and old.get("dispatched", old["status"] == "RUNNING"):
        await finish(v, job, old, "UNKNOWN", "OPERATION_RESULT_UNKNOWN")
        raise AgentError("OPERATION_RESULT_UNKNOWN", 409)
    deadline = datetime.fromisoformat(old["deadline"])
    if deadline <= now() or old["attempts"] >= old["maxAttempts"]:
        expired = deadline <= now()
        code = "CONTENT_GRANT_EXPIRED" if expired else "ATTEMPTS_EXHAUSTED"
        await finish(v, job, old, "EXPIRED" if expired else "FAILED", code)
        raise AgentError(code)
    check(revision(v) == old["revision"] and v.stage == old["stage"], "MODEL_REVISION_UNAVAILABLE", 409)
    v.require_models(vision=False, audio=True, processing=True)
    state = {
        **old,
        "status": "RUNNING",
        "dispatched": False,
        "attempts": old["attempts"] + 1,
        "fence": old["fence"] + 1,
        "leaseUntil": min(now() + timedelta(seconds=180), deadline).isoformat(),
    }
    store = v.svc.store
    check(await store.replace(*WORK, job, old, state), "STORAGE_FENCED", 409)
    grant, identity = state["grant"], state["identity"]
    start, end = state["start"], state["end"]

    # A pooled heartbeat can begin a transaction while invoke() is committing.
    # Serialize this job's copy/compare/commit and the in-memory state swap.
    state_lock = asyncio.Lock()

    async def save(**fields):
        nonlocal state
        async with state_lock:
            async with store.transaction() as tx:
                updated = {**state, **fields}
                check(
                    await tx.get(*WORK, job) == state and now() < datetime.fromisoformat(state["leaseUntil"]),
                    "STORAGE_FENCED",
                    409,
                )
                await tx.put(*WORK, job, updated)
            state = updated

    async def invoke():
        media = await v.processing_media(grant, identity["durationMs"], start, end, True)
        await v.checkpoint(grant, "DISPATCH")
        await save(dispatched=True)
        return await processing_transcript(v, media)

    try:
        async with asyncio.timeout((deadline - now()).total_seconds()):
            changed(grant["asset"] == identity["asset"])
            await v.checkpoint(grant, "CLAIM")
            if not state["staged"]:
                task = asyncio.create_task(invoke())
                try:
                    while not task.done():
                        if not (await asyncio.wait([task], timeout=30))[0]:
                            await v.checkpoint(grant, "DISPATCH")
                            await save(leaseUntil=min(now() + timedelta(seconds=180), deadline).isoformat())
                    body = receipt(v, identity, task.result())
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                await save(staged={"digest": digest(body), "body": body}, dispatched=False)
            row = state["staged"]
            clip = checked_clip(v, identity, row)
            check(
                (clip["clipStartMs"], clip["clipEndMs"]) == (start, end),
                "CONTENT_RESULT_UNAVAILABLE",
                503,
            )
            await v.checkpoint(grant, "COMMIT")
            check(await finish(v, job, state, "SUCCEEDED"), "STORAGE_FENCED", 409)
    except TimeoutError:
        if state.get("dispatched"):
            await finish(v, job, state, "UNKNOWN", "OPERATION_RESULT_UNKNOWN")
            raise AgentError("OPERATION_RESULT_UNKNOWN", 409) from None
        await finish(v, job, state, "EXPIRED", "CONTENT_GRANT_EXPIRED")
        raise AgentError("CONTENT_GRANT_EXPIRED") from None
    except AgentError as exc:
        status = "REVOKED" if exc.code in REVOKED else "FAILED"
        if state.get("dispatched") and exc.code not in REVOKED:
            await finish(v, job, state, "UNKNOWN", "OPERATION_RESULT_UNKNOWN")
            raise AgentError("OPERATION_RESULT_UNKNOWN", 409) from exc
        if exc.code in TRANSIENT and state["attempts"] < state["maxAttempts"]:
            status = "RETRY_WAIT"
        await finish(v, job, state, status, exc.code)
        raise


async def poll_transcripts(v):
    if v.transcriber.locked():
        return
    async with v.transcriber:
        jobs = await v.svc.store.due(*ACTIVE, rotate=True)
        queue = sorted(
            (item.get("queuedAt", ""), job) for job, item in jobs.items() if item["revision"] == revision(v)
        )
        for index, (_, job) in enumerate(queue):
            state = await v.svc.store.get(*WORK, job)
            if not state or datetime.fromisoformat(state["leaseUntil"]) > now():
                continue
            try:
                await process(v, job, state)
            except AgentError:
                # The durable task carries the failure code. Give other units a chance.
                continue
            if index + 1 < len(queue):
                v.wake_transcriber.set()
            break
