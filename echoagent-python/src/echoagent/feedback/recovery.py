"""Resume only acknowledged work. Do not persist website credentials or planner transcripts."""

from ..contracts import AgentError, Outcome
from ..ledger import fingerprint
from .stores import active, check_deadline, checked_job, save_job


def uncertain(job):
    return bool(
        job.get("pending_plan")
        or job.get("pending_call")
        or job.get("video_reserved")
        or job.get("vector_reserved")
        and "selected" not in job
        and not job.get("degraded_reason")
    )


def recoverable(job) -> bool:
    return bool(
        job
        and (
            job.get("workflow") == "feedback-v2"
            or job.get("workflow") == "native-feedback-v1"
            and "planning_usage" in job
        )
        and isinstance(job.get("request"), dict)
        and job["request"].get("videoId")
        and job.get("phase") in {"SNAPSHOTTING", "ANALYZING", "WAITING_AUTH"}
        and not uncertain(job)
    )


def spend(job):
    try:
        plan_calls, plan_tokens = job.get("planning_usage", (0, 0))
        video_calls, video_tokens = job.get("video_usage", (0, 0))
        calls = plan_calls, video_calls, job["model_calls"]
        tokens = plan_tokens, video_tokens, job["charged_tokens"]
        if any(type(n) is not int or n < 0 for n in (*calls, *tokens)):
            raise AgentError("INVALID_OPERATION_STATE")
        return sum(calls), sum(tokens)
    except (KeyError, ValueError, TypeError) as exc:
        raise AgentError("INVALID_OPERATION_STATE") from exc


def _audited(row):
    live = row.get("liveMeter") or {}
    return live.get("calls", row["snapshot"].get("totalModelCalls", 0)), live.get(
        "tokens", row.get("usage", 0)
    )


def _verify(row, job):
    delivery = row.get("deliveryHash")
    if delivery and (not job or job.get("phase") not in {"READY", "NEEDS_INPUT", "WAITING_AUTH"}):
        raise AgentError("INVALID_OPERATION_STATE")
    if not job:
        if row.get("liveMeter") or row["snapshot"].get("totalModelCalls"):
            raise AgentError("OPERATION_RESULT_UNKNOWN")
        return
    if uncertain(job):
        raise AgentError("OPERATION_RESULT_UNKNOWN")
    check_deadline(job)
    if not delivery and not recoverable(job):
        raise AgentError("OPERATION_RESULT_UNKNOWN")
    # The model adapter audits dispatch first. Checkpoints must match the
    # cumulative bill, even after multiple renewals. A staged delivery has
    # its own final meter, including planner calls on pre-checkpoint jobs.
    if not delivery and spend(job) != _audited(row):
        raise AgentError("OPERATION_RESULT_UNKNOWN")


async def _inspect(svc, owner, rid, *, renew):
    async with svc.store.transaction() as tx:
        row = await active(tx, owner, rid)
        job = await checked_job(tx, owner, rid, row)
        if (
            job
            and not job.get("workflow")
            and job.get("phase") == "WAITING_AUTH"
            and not row.get("deliveryHash")
        ):
            # An old, partial pause marker can be exposed but cannot start paid work.
            check_deadline(job)
            return row, job
        _verify(row, job)
        if renew and job and job["phase"] != "WAITING_AUTH":
            job.update(phase="WAITING_AUTH", error_code="AUTH_CONTEXT_EXPIRED")
            await save_job(tx, owner, rid, row, job)
        return row, job


async def pause(svc, owner, rid):
    """Authorization may also expire after the outcome has been durably staged."""
    try:
        _, job = await _inspect(svc, owner, rid, renew=True)
        return bool(job)
    except AgentError:
        return False


async def renewal_target(svc, owner, rid, *, replay=False):
    if replay:
        # An acknowledged worker may be inside a paid call. Only its receipt can
        # be returned here. Never use this path to start or recover that call.
        async with svc.store.transaction() as tx:
            row = await active(tx, owner, rid)
            job = await checked_job(tx, owner, rid, row)
            if job:
                check_deadline(job)
    else:
        row, job = await _inspect(svc, owner, rid, renew=False)
        if row.get("phase") != "waiting_auth" or not job or job.get("phase") != "WAITING_AUTH":
            raise AgentError("INVALID_OPERATION_STATE")
    if not job or not isinstance(job.get("request"), dict) or not job["request"].get("videoId"):
        raise AgentError("INVALID_OPERATION_STATE")
    return str(job["request"]["videoId"]), row.get("authGeneration", 0)


async def recover(svc, owner, rid, row, demo):
    """A real owner must present credentials again. Demo runs can use their isolated principal."""
    try:
        row, job = await _inspect(svc, owner, rid, renew=owner not in demo)
        if job and job["phase"] == "WAITING_AUTH":
            if row.get("phase") != "waiting_auth":
                await svc.ledger.transition(
                    owner, rid, "WAITING_OPERATION", "WAITING_OPERATION", "waiting_auth"
                )
            return
        if owner not in demo or (not job and svc.model):
            raise AgentError("OPERATION_RESULT_UNKNOWN")
        svc.schedule(demo[owner], rid, resume=True)
    except AgentError as exc:
        await svc.ledger.stop(owner, rid, code=exc.code)


async def resume_delivery(svc, p, rid, counter):
    """Check the current record again after waiting for capacity, before doing any work."""
    async with svc.store.transaction() as tx:
        row = await active(tx, p.owner, rid)
        job = await checked_job(tx, p.owner, rid, row)
        _verify(row, job)
        delivery = await tx.get(p.owner, "pending_delivery", rid)
        # record_usage archives previous segments on each pause. Only the
        # current, not yet archived segment might have been interrupted.
        counter.observations = row.get("liveMeter", {}).get("observations", [])
        if delivery is None and not row.get("deliveryHash"):
            if not job and (svc.model or svc.bridge.base_url):
                raise AgentError("OPERATION_RESULT_UNKNOWN")
            return None
        if not delivery or row.get("deliveryHash") != fingerprint([p.owner, rid, delivery]):
            raise AgentError("INVALID_OPERATION_STATE")
        if (delivery["calls"], delivery["tokens"]) != _audited(row):
            raise AgentError("OPERATION_RESULT_UNKNOWN")
        counter.calls, counter.tokens = delivery["calls"], delivery["tokens"]
        return Outcome(**delivery["outcome"])
