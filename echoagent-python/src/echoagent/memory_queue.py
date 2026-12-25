"""Durable queue for local automatic preferences. No provider calls or copied message text."""

import asyncio
import logging
from uuid import uuid4

from . import memory_learning
from .ledger import fingerprint

PENDING = "memory_pending"
MAX_BATCH = 16
log = logging.getLogger(__name__)


def _source(owner, row):
    snap = row["snapshot"]
    if (
        not row.get("allowAutoMemory")
        or snap["status"] != "SUCCEEDED"
        or not row["meta"].get("plainChat")
        or row["request"].get("context")
        or row["tools"]
        or row["evidence"]
        or snap.get("task")
        or not memory_learning.candidate(row["request"]["message"], False)
    ):
        return None
    return fingerprint(
        [
            owner,
            snap["sessionId"],
            snap["runId"],
            snap["turnSeq"],
            snap["createdAt"],
            row["request"],
            row["memoryEpochs"],
            row["memorySequence"],
        ]
    )


async def enqueue(tx, owner, row):
    from .memory import settings

    source = _source(owner, row)
    if not source:
        return
    # Admission is not sufficient: OFF -> ON and reset also invalidate the source.
    conf = await settings(tx, owner)
    if (
        conf["mode"] != "ON"
        or not conf["autoExtract"]
        or row["memoryEpochs"] != [conf["consentEpoch"], conf["eraseEpoch"]]
    ):
        return
    snap = row["snapshot"]
    rid = snap["runId"]
    epoch, erase = row["memoryEpochs"]
    job = dict(id=str(uuid4()), runId=rid, epoch=epoch, eraseEpoch=erase, attempts=0, status="PENDING")
    await tx.put(owner, "memory_jobs", rid, job)
    await tx.put(
        "_", PENDING, rid, dict(owner=owner, job=job["id"], source=source, created=snap["createdAt"])
    )


async def _consume(tx, rid, item, enabled):
    from .memory import extract

    owner = item["owner"]
    job = await tx.get(owner, "memory_jobs", rid)
    if not job or job.get("id") != item["job"] or job["status"] != "PENDING":
        return
    if enabled:
        row = await tx.get(owner, "runs", rid)
        if row and item["source"] == _source(owner, row):
            snap = row["snapshot"]
            session = await tx.get(owner, "sessions", snap["sessionId"])
            index = snap["turnSeq"] - 1
            if session and index >= 0 and session["runs"][index : index + 1] == [rid]:
                if await extract(tx, owner, rid, job["epoch"], job["eraseEpoch"], job):
                    return
    job.update(status="CANCELLED", errorCode="MEMORY_CONTEXT_CHANGED")
    await tx.put(owner, "memory_jobs", rid, job)


async def drain(store, enabled=True):
    # The store holds the single writer fence. Claim, content mutation, receipt
    # and removal are atomic. A crash leaves the original pending row retryable.
    pending = await store.scan("_", PENDING)
    # Within a batch let the newest correction establish the ordering barrier first.
    batch = sorted(pending, key=lambda key: pending[key]["created"])[:MAX_BATCH]
    for rid in reversed(batch):
        async with store.transaction() as tx:
            if await tx.get("_", PENDING, rid) != pending[rid]:
                continue
            await _consume(tx, rid, pending[rid], enabled)
            await tx.delete("_", PENDING, rid)
    return len(batch)


async def worker(store):
    while True:
        try:
            if await drain(store) == MAX_BATCH:
                continue
        except Exception as error:
            log.error("Automatic memory processing failed [%s]", type(error).__name__)
        await asyncio.sleep(1)
