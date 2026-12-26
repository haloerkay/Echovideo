"""Immutable snapshot chunks, published by attaching a verified manifest to the job."""

import hashlib
from dataclasses import asdict
from datetime import UTC, datetime
from uuid import uuid4

from ..contracts import AgentError
from ..ledger import event, fingerprint, load
from ..model import usage
from .reading import RANKED
from .snapshot import Receipt, Unit, compact, counts

JOBS = "feedback_jobs"
CHUNKS = "feedback_chunks"
CHUNK_BYTES = 512 * 1024


def _digest(data: bytes) -> dict:
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def check_deadline(record):
    try:
        if datetime.now(UTC) >= datetime.fromisoformat(record["deadline"]):
            raise AgentError("DEADLINE_EXCEEDED")
    except (KeyError, ValueError, TypeError) as exc:
        raise AgentError("INVALID_OPERATION_STATE") from exc


async def active(tx, owner: str, rid: str) -> dict:
    row = await load(tx, owner, rid)
    snap = row["snapshot"]
    op = snap.get("operation") or {}
    if (
        snap["status"] != "WAITING_OPERATION"
        or snap["runId"] != rid
        or op.get("id") != rid
        or op.get("kind") != "feedback-analysis"
    ):
        raise AgentError("INVALID_OPERATION_STATE")
    check_deadline(row)
    return row


async def checked_job(tx, owner, rid, row):
    job = await tx.get(owner, JOBS, rid)
    if job is not None and (not isinstance(job, dict) or job.get("job_id") != rid):
        raise AgentError("INVALID_OPERATION_STATE")
    # Older jobs have neither a sequence nor a digest. Once upgraded, losing
    # either side must never be mistaken for an unstarted operation.
    if "feedbackHash" in row or (job and "checkpoint" in job):
        if not job or row.get("feedbackHash") != fingerprint([owner, rid, job]):
            raise AgentError("INVALID_OPERATION_STATE")
    return job


async def save_job(tx, owner, rid, row, job):
    job["checkpoint"] = job.get("checkpoint", 0) + 1
    row["feedbackHash"] = fingerprint([owner, rid, job])
    await tx.put(owner, JOBS, rid, job)
    await tx.put(owner, "runs", rid, row)


def _handoff(result, calls, tokens):
    return dict(outcome=asdict(result), calls=calls, tokens=tokens)


async def persist(store, owner: str, job: dict, *, result=None):
    # The session may have been deleted or this turn superseded during a remote call.
    async with store.transaction() as tx:
        rid = job["job_id"]
        row = await active(tx, owner, rid)
        previous = await checked_job(tx, owner, rid, row)
        check_deadline(job)
        if (
            row.get("deliveryHash")
            or (previous or {}).get("checkpoint") != job.get("checkpoint")
            or previous is not None
            and any(previous.get(key) != job.get(key) for key in ("evidence_id", "request", "demo"))
        ):
            raise AgentError("INVALID_OPERATION_STATE")
        phase = job.get("phase")
        # The client may act on WAITING_AUTH immediately. Emit it only in
        # Ledger.transition, after both halves of the handoff are durable.
        if phase in {"SNAPSHOTTING", "ANALYZING", "READY"}:
            counters = {k: job.get(k, 0) for k in ("completed_work", "model_calls", "charged_tokens")}
            info = dict(stage="feedback_analysis", phase=phase, **counters)
            if info != row.get("analysisProgress"):
                event(row, "PROGRESS", info)
                row["analysisProgress"] = info
        if result is not None and phase in {"READY", "NEEDS_INPUT"}:
            # Separate the paid result from the user-visible artifact. A crash at
            # handoff must not require another provider request.
            meter = usage.get()
            from .followup import offer

            original = ""
            if reply := row["request"].get("replyToRunId"):
                # The reduced clarification can omit a negative report preference.
                parent = await tx.get(owner, "runs", reply)
                if (
                    not parent
                    or reply != row["previous"]
                    or parent["snapshot"]["sessionId"] != row["snapshot"]["sessionId"]
                ):
                    raise AgentError("INVALID_OPERATION_STATE")
                original = parent["request"]["message"]
            offer(row, job, result, original)
            delivery = _handoff(result, meter.calls if meter else 0, meter.tokens if meter else 0)
            row["deliveryHash"] = fingerprint([owner, rid, delivery])
            await tx.put(owner, "pending_delivery", rid, delivery)
        await save_job(tx, owner, rid, row, job)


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
        await active(tx, owner, job_id)
        await tx.put(owner, CHUNKS, key, value)
    return ref


async def load_chunks(store, owner: str, job: dict, *, facts=None) -> tuple[list[Unit], Receipt]:
    manifest = job["manifest"]
    # A terminal run has dropped its checkpoint hash. Bind replay to the
    # separately delivered receipt, including the order and hashes of chunks.
    if facts is not None and (
        facts.get("jobId") != job["job_id"]
        or facts.get("request") != job["request"]
        or facts.get("counts") != manifest["receipt"]["counts"]
        or facts.get("dataAsOf") != manifest["receipt"]["dataAsOf"]
        or "snapshotHash" in facts
        and facts["snapshotHash"] != fingerprint(manifest)
    ):
        raise AgentError("STORAGE_CORRUPT")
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


async def verify_handoff(tx, owner, rid, row, out, calls, tokens):
    """Commit only the acknowledged result, including its original report and meter."""
    job = await checked_job(tx, owner, rid, row)
    if not job or not row.get("deliveryHash"):
        raise AgentError("INVALID_OPERATION_STATE")
    observed = _handoff(out, calls, tokens)
    if row["deliveryHash"] != fingerprint([owner, rid, observed]):
        raise AgentError("INVALID_EVIDENCE")
    if out.clarification:
        return
    receipt = out.evidence[0] if len(out.evidence) == 1 else {}
    facts = receipt.get("feedback", {})
    if (
        receipt.get("id") != job["evidence_id"]
        or facts.get("jobId") != rid
        or facts.get("request") != job["request"]
        or facts.get("demo") is not job["demo"]
        or "ranked_read" in job
        and (facts.get("protocol") != RANKED or job["ranked_read"] != facts.get("read_coverage"))
        or out.meta.get("feedbackRunId") != rid
        or out.meta.get("videoId") != str(job["request"]["videoId"])
        or out.meta.get("readable")
    ):
        raise AgentError("INVALID_EVIDENCE")
