"""Controller parity for the 11 independent video endpoints."""

from uuid import UUID

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from .bridge import check, video, video_id
from .index import index
from .transcripts import Citation, Query, read

router = APIRouter(prefix="/videos/{videoId}", tags=["video"])


class NewNotes(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sourceVersion: str


async def viewer(request, vid, feature=None):
    svc = request.app.state.service
    v = video(svc)
    if feature:
        check(getattr(v, feature), "NOT_FOUND", 404)
    return v, await svc.authenticate(request), video_id(vid)


def private(data, status=200):
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})


@router.get("/index")
@router.post("/index")
@router.delete("/index")
async def video_index(request: Request, videoId: str):
    v, p, vid = await viewer(request, videoId)
    return private(await index(v.svc, p, vid, request.method))


@router.get("/transcript/identity")
async def identity(request: Request, videoId: str):
    v, p, vid = await viewer(request, videoId, "transcripts")
    return private(await v.identity(p, vid))


@router.post("/transcript/query")
async def query(request: Request, videoId: str, body: Query):
    v, p, vid = await viewer(request, videoId, "transcripts")
    return private(await read(v, p, vid, body))


@router.post("/transcript/citation")
async def citation(request: Request, videoId: str, body: Citation):
    v, p, vid = await viewer(request, videoId, "transcripts")
    return private(await read(v, p, vid, body.context, body.citationId))


async def notes(request, vid, job=None, operation="lookup", key=None, version=None):
    from .notes import handle

    v, p, vid = await viewer(request, vid, "notes")
    data = await handle(v, p, vid, job, operation, key, version)
    return private(data, 202 if request.method == "POST" else 200)


@router.get("/notes")
async def lookup(request: Request, videoId: str):
    return await notes(request, videoId)


@router.post("/notes", status_code=202)
async def create(request: Request, videoId: str, body: NewNotes, key: str = Header(alias="Idempotency-Key")):
    return await notes(request, videoId, operation="create", key=key, version=body.sourceVersion)


@router.get("/notes/{jobId}")
async def current(request: Request, videoId: str, jobId: UUID):
    return await notes(request, videoId, str(jobId))


@router.post("/notes/{jobId}/retry", status_code=202)
async def retry(request: Request, videoId: str, jobId: UUID):
    return await notes(request, videoId, str(jobId), "retry")


@router.get("/notes/{jobId}/document")
async def document(request: Request, videoId: str, jobId: UUID):
    return await notes(request, videoId, str(jobId), "document")
