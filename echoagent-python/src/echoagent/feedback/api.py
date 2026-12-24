from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from ..contracts import AgentError
from .reading import original
from .reports import CSP
from .stores import JOBS, load_chunks

router = APIRouter()
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


async def _get_job(svc, p, rid):
    snap = await svc.owned(p, rid)
    job = await svc.store.get(p.owner, JOBS, rid)
    if not job or job["job_id"] != rid:
        raise AgentError("RESULT_NOT_FOUND", 404)
    await svc.bridge.require(p, str(job["request"]["videoId"]))
    return snap, job


@router.get("/runs/{run_id}/analysis")
async def progress(request: Request, run_id: UUID):
    svc = request.app.state.service
    p = await svc.authenticate(request)
    snap, job = await _get_job(svc, p, str(run_id))
    if snap["status"] in ("CANCELLED", "FAILED"):
        job.update(phase=snap["status"], error_code=snap["errorCode"] or snap["status"])
    fields = ("job_id", "phase", "completed_work", "model_calls", "charged_tokens", "deadline", "error_code")
    return {key: job[key] for key in fields}


@router.post("/runs/{run_id}/analysis/resume")
async def resume(request: Request, run_id: UUID):
    svc = request.app.state.service
    p = await svc.authenticate(request)
    rid = str(run_id)
    snap = await svc.owned(p, rid)
    job = await svc.store.get(p.owner, JOBS, rid)
    if (
        snap["status"] != "WAITING_OPERATION"
        or not job
        or job["job_id"] != rid
        or job["phase"] != "WAITING_AUTH"
        or (snap.get("operation") or {}).get("id") != rid
        or datetime.now(UTC) >= datetime.fromisoformat(job["deadline"])
    ):
        raise AgentError("INVALID_OPERATION_STATE")
    await svc.bridge.require(p, str(job["request"]["videoId"]))
    return await svc.resume(p, rid)


async def _report(svc, p, rid, aid):
    record = await svc.artifact(p, rid, aid)
    if not aid.startswith("rp_") or record["mediaType"] != "text/html":
        raise AgentError("RESULT_NOT_FOUND", 404)
    return record


@router.get("/runs/{run_id}/reports/{artifact_id}")
async def html_report(request: Request, run_id: UUID, artifact_id: str):
    svc = request.app.state.service
    p = await svc.authenticate(request)
    artifact = await _report(svc, p, str(run_id), artifact_id)
    return HTMLResponse(artifact["content"], headers={**_HEADERS, "Content-Security-Policy": CSP})


@router.get("/runs/{run_id}/reports/{artifact_id}/json")
async def report_json(request: Request, run_id: UUID, artifact_id: str):
    svc = request.app.state.service
    p = await svc.authenticate(request)
    rid = str(run_id)
    artifact = await _report(svc, p, rid, artifact_id)
    snap, job = await _get_job(svc, p, rid)
    if (
        job.get("artifact_id") != artifact_id
        or artifact.get("evidenceId") != job["evidence_id"]
        or job["evidence_id"] not in snap["answer"]["evidenceIds"]
        or job["phase"] != "READY"
    ):
        raise AgentError("RESULT_NOT_FOUND", 404)
    rows, _ = await load_chunks(svc.store, p.owner, job)
    await svc.bridge.require(p, str(job["request"]["videoId"]))
    return JSONResponse(
        {**job["report"], "originalSearchPool": [original(u) for u in rows]}, headers=_HEADERS
    )
