"""Immutable snapshot chunks, published by attaching a verified manifest to the job."""

import hashlib
from dataclasses import asdict
from uuid import uuid4

from ..contracts import AgentError
from ..ledger import event, fingerprint, load
from ..model import usage
from .snapshot import Receipt, Unit, compact, counts

JOBS = "feedback_jobs"
CHUNKS = "feedback_chunks"
CHUNK_BYTES = 512 * 1024


def _digest(data: bytes) -> dict:
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


async def _require_active(tx, owner: str, job_id: str) -> None:
    snap = (await load(tx, owner, job_id))["snapshot"]
    if snap["status"] != "WAITING_OPERATION" or (snap["operation"] or {}).get("id") != job_id:
        raise AgentError("INVALID_OPERATION_STATE")


async def persist(store, owner: str, job: dict, *, result=None):
    # The session may have been deleted or this turn superseded during a remote call.
    async with store.transaction() as tx:
        rid = job["job_id"]
        await _require_active(tx, owner, rid)
        row = await load(tx, owner, rid)
        phase = job.get("phase")
        # The client may act on WAITING_AUTH immediately. Emit it only in
        # Ledger.transition, after both halves of the handoff are durable.
        if phase in {"SNAPSHOTTING", "ANALYZING", "READY"}:
            counters = {k: job.get(k, 0) for k in ("completed_work", "model_calls", "charged_tokens")}
            info = dict(stage="feedback_analysis", phase=phase, **counters)
            if info != row.get("analysisProgress"):
                event(row, "PROGRESS", info)
                row["analysisProgress"] = info
                await tx.put(owner, "runs", rid, row)
        if result is not None and phase == "READY":
            # Separate the paid result from the user-visible artifact. A crash at
            # handoff must not require another provider request.
            meter = usage.get()
            delivery = dict(
                outcome=asdict(result), calls=meter.calls if meter else 0, tokens=meter.tokens if meter else 0
            )
            row["deliveryHash"] = fingerprint([owner, rid, delivery])
            await tx.put(owner, "pending_delivery", rid, delivery)
            await tx.put(owner, "runs", rid, row)
        await tx.put(owner, JOBS, rid, job)


async def save_chunks(store, owner: str, job: dict, rows: list[Unit], receipt: Receipt) -> dict:
    partitions = {}
    for source in job["request"]["sources"]:
        partitions[source] = []
        pending = []
        size = 0
        for unit in rows:
            if unit.source != source:
                continue
            data = unit.model_dump(mode="json")
            length = len(compact(data)) + 1
            if size + length > CHUNK_BYTES:
                partitions[source].append(await _save(store, owner, job["job_id"], pending))
                pending, size = [], 0
            pending.append(data)
            size += length
        if pending:
            partitions[source].append(await _save(store, owner, job["job_id"], pending))
    return {
        "receipt": receipt.model_dump(mode="json"),
        "partitions": partitions,
        "job_id": job["job_id"],
        "request": job["request"],
        "version": "shared-feedback-snapshot-v1",
    }


async def _save(store, owner: str, job_id: str, rows: list[dict]) -> dict:
    key = f"fb_{uuid4().hex}.json"
    value = {"job": job_id, "rows": rows}
    ref = {"key": key, **_digest(compact(value))}
    async with store.transaction() as tx:
        await _require_active(tx, owner, job_id)
        await tx.put(owner, CHUNKS, key, value)
    return ref


async def load_chunks(store, owner: str, job: dict) -> tuple[list[Unit], Receipt]:
    manifest = job["manifest"]
    if (
        manifest["job_id"] != job["job_id"]
        or manifest["request"] != job["request"]
        or manifest["version"] != "shared-feedback-snapshot-v1"
        or set(manifest["partitions"]) != set(job["request"]["sources"])
    ):
        raise AgentError("STORAGE_CORRUPT")
    rows = []
    receipt = Receipt.model_validate(manifest["receipt"])
    for source in job["request"]["sources"]:
        for ref in manifest["partitions"][source]:
            value = await store.get(owner, CHUNKS, ref["key"])
            if (
                not value
                or value["job"] != job["job_id"]
                or ref != {"key": ref["key"], **_digest(compact(value))}
            ):
                raise AgentError("STORAGE_CORRUPT")
            batch = [Unit.model_validate(data) for data in value["rows"]]
            if any(u.source != source for u in batch):
                raise AgentError("STORAGE_CORRUPT")
            rows.extend(batch)
    if len(rows) != len({u.id for u in rows}) or counts(rows) != receipt.counts:
        raise AgentError("STORAGE_CORRUPT")
    return rows, receipt
