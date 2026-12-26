from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

from ..contracts import AgentError
from .reading import original
from .reports import CSP
from .stores import JOBS, load_chunks

router = APIRouter()
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


async def _get_job(svc, p, rid):
    row = await svc.record(p, rid)
    job = await svc.store.get(p.owner, JOBS, rid)
    if (
        not isinstance(job, dict)
        or job.get("job_id") != rid
        or not isinstance(job.get("request"), dict)
        or not job["request"].get("videoId")
    ):
        raise AgentError("RESULT_NOT_FOUND", 404)
    await svc.bridge.require(p, str(job["request"]["videoId"]))
    return row, job


@router.get("/runs/{run_id}/analysis")
async def progress(request: Request, run_id: UUID):
    svc = request.app.state.service
    p = await svc.authenticate(request)
    row, job = await _get_job(svc, p, str(run_id))
    snap = row["snapshot"]
    if snap["status"] in ("CANCELLED", "FAILED"):
        job.update(phase=snap["status"], error_code=snap["errorCode"] or snap["status"])
    fields = ("job_id", "phase", "completed_work", "model_calls", "charged_tokens", "deadline", "error_code")
    return {key: job[key] for key in fields}


@router.post("/runs/{run_id}/analysis/resume")
async def resume(request: Request, run_id: UUID):
    svc = request.app.state.service
    p = await svc.authenticate(request)
    return await svc.resume(p, run_id)


async def _report(svc, p, rid, aid):
    record = await svc.artifact(p, rid, aid)
    if not aid.startswith("rp_") or record["mediaType"] != "text/html":
        raise AgentError("RESULT_NOT_FOUND", 404)
    return record


@router.get(
    "/runs/{run_id}/reports/{artifact_id}",
    response_class=Response,
    responses={200: {"content": {"text/html": {"schema": {"type": "string"}}}}},
)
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
    if "javaSha256" in artifact:
        # Older Java reports can be HTML-only. Never synthesize a structured report.
        from ..java_history import creator_report

        _, doc = await svc.artifact_record(p, rid)
        report = doc.get("javaReports", {}).get(artifact_id)
        if not report:
            raise AgentError("RESULT_NOT_FOUND", 404)
        return JSONResponse(creator_report(report), headers=_HEADERS)
    row, job = await _get_job(svc, p, rid)
    snap = row["snapshot"]
    facts = next(
        (
            entry.get("feedback")
            for entry in row["evidence"]
            if entry["runId"] == rid and entry["id"] == job["evidence_id"]
        ),
        None,
    )
    if (
        job.get("artifact_id") != artifact_id
        or not facts
        or facts.get("artifactId") != artifact_id
        or facts.get("topics") != job["report"]["topics"]
        or facts.get("scope") != job["report"]["scope"]
        or artifact.get("evidenceId") != job["evidence_id"]
        or job["evidence_id"] not in snap["answer"]["evidenceIds"]
        or job["phase"] != "READY"
    ):
        raise AgentError("RESULT_NOT_FOUND", 404)
    rows, _ = await load_chunks(svc.store, p.owner, job, facts=facts)
    await svc.bridge.require(p, str(job["request"]["videoId"]))
    await svc.require_replay(p, row)
    report = {**job["report"], "originalSearchPool": [original(u) for u in rows]}
    if details := report.get("videoDetails"):
        # FeedbackCompressionProperties defaults for the JSON viewer. Don't
        # modify the frozen job or infer dialogue from a visual summary.
        report["videoDetails"] = {
            **details,
            "peakFrames": details.get("peakFrames", []),
            "transcriptAvailable": details.get("transcriptAvailable") is True,
            "momentMatchMaxGapMs": 15_000,
        }
    return JSONResponse(report, headers=_HEADERS)
