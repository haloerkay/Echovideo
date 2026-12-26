"""Independent, bounded consumers. Only the database queue determines what is runnable."""

import asyncio
import logging

from . import feedback
from .business import _DEMO_OWNERS
from .contracts import AgentError
from .feedback.recovery import _inspect
from .ledger import ACTIVE

log = logging.getLogger(__name__)


async def principal(svc, lease):
    if svc.bridge.base_url:
        if svc.grants:
            return await svc.grants.receive(lease)
    else:
        # These are the fixed, isolated demo identities. Never use them with a website.
        for name in _DEMO_OWNERS:
            p = await svc.bridge.principal(name)
            if p.owner == lease.owner:
                return p
    raise AgentError("AUTH_CONTEXT_EXPIRED", 401)


async def run_claimed(svc, owner, rid, p=None, resume=False):
    async with svc.leases.hold(owner, "run", rid) as lease:
        if not lease:
            return
        row = await svc.store.get(owner, "runs", rid)
        if not row or (status := row["snapshot"]["status"]) not in ACTIVE:
            return
        if row.get("phase") == "waiting_auth" and not resume:
            return
        try:
            svc.restore(row)
            if status == "RUNNING":
                # Never re-enter prepare/model/tool based on a progress event alone.
                if not row.get("graphHash"):
                    unknown = row.get("liveMeter") or row.get("toolSpans") or row.get("planning")
                    raise AgentError("OPERATION_RESULT_UNKNOWN" if unknown else "RUNNER_LOST")
                await svc.saver.latest(owner, rid)
            if status == "WAITING_OPERATION":
                if row.get("compound"):
                    raise AgentError("OPERATION_RESULT_UNKNOWN")
                # Reconcile a crash between pausing the job and journalling the
                # pause. Only a newly authorized resume may release this gate.
                row, job = await _inspect(svc, owner, rid, renew=False)
                if (
                    job
                    and job["phase"] == "WAITING_AUTH"
                    and not resume
                    and row.get("phase") != "resume_ready"
                ):
                    await svc.ledger.transition(owner, rid, status, status, "waiting_auth")
                    return
                # resume_delivery repeats the checks after capacity is granted.
                resume = True
            if p is None:
                p = await principal(svc, lease)
            if p.owner != owner:
                raise AgentError("FORBIDDEN", 403)
        except AgentError as exc:
            if status == "WAITING_OPERATION" and exc.code in {"UNAUTHORIZED", "AUTH_CONTEXT_EXPIRED"}:
                if await feedback.pause(svc, owner, rid):
                    await svc.ledger.transition(owner, rid, status, status, "waiting_auth")
                    return
            await svc.ledger.stop(owner, rid, code=exc.code)
            return
        await svc.work(p, rid, resume)


async def tick(svc, cursor):
    from .video.index import poll_indexes

    # In combined mode live website credentials stay with the local producer.
    if svc.settings.process_role == "worker" or not svc.bridge.base_url:
        await poll_indexes(svc)
    available = svc.settings.workers - len(svc.inflight)
    if available <= 0:
        return cursor
    pending = await svc.store.due("_", "active", ready=True, limit=min(256, available), rotate=True)
    ids = sorted(rid for rid, item in pending.items() if not item.get("paused"))
    if not ids:
        return 0
    cursor %= len(ids)
    for rid in ids[cursor:] + ids[:cursor]:
        if len(svc.inflight) >= svc.settings.workers:
            break
        cursor += 1
        if rid in svc.inflight:
            continue
        owner = pending[rid]["owner"]
        if svc.bridge.base_url and svc.settings.process_role == "all":
            continue
        worker = svc.spawn(run_claimed(svc, owner, rid))
        svc.inflight[rid] = worker
        worker.add_done_callback(lambda _, key=rid: svc.inflight.pop(key, None))
    return cursor


async def dispatch(svc):
    cursor = 0
    while True:
        try:
            cursor = await tick(svc, cursor)
        except Exception as exc:
            log.warning("Worker queue unavailable [%s]", type(exc).__name__)
        await asyncio.sleep(0.25)
