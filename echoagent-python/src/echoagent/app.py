"""Public Java-compatible HTTP surface. Start one Uvicorn worker per database."""

import asyncio
import json
import re
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import APIRouter, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.exc import SQLAlchemyError

from . import business, feedback, interaction, memory, telemetry, video
from .config import Settings
from .contracts import AgentError
from .ledger import ACTIVE
from .service import Service


class Page(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    videoId: str
    videoTitle: str | None = Field(default="", max_length=160)
    playbackMs: int | None = Field(None, ge=0, le=3600000)
    sourceVersion: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def check(self):
        if not business.valid_id(self.videoId) or business.java_length(self.videoTitle or "") > 160:
            raise ValueError
        return self


class CreateRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=2000)
    sessionId: UUID | None = None
    replyToRunId: UUID | None = None
    context: Page | None = None
    modelId: str | None = Field(None, max_length=64)

    @model_validator(mode="after")
    def normalize(self):
        if business.java_length(self.message) > 2000:
            raise ValueError
        text = self.message.strip()
        legacy = re.search(r"\n\n\[页面上下文：当前视频([1-9][0-9]{0,18})。\]$", text)
        if legacy:
            page = Page(videoId=legacy[1])
            if self.context and self.context != page:
                raise ValueError
            self.context = page
            text = text[: legacy.start()].strip()
        if not text:
            raise ValueError
        self.message = text
        return self


router = APIRouter()


async def actor(request):
    svc = request.app.state.service
    return svc, await svc.authenticate(request)


@router.post("/runs", status_code=202)
async def create(
    request: Request,
    body: CreateRun,
    response: Response,
    key: str | None = Header(None, alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_.:-]{1,128}$"),
):
    svc, p = await actor(request)
    snap = await svc.create(p, body.model_dump(mode="json", exclude_none=True), key)
    response.headers["X-Trace-ID"] = snap["traceId"]
    response.headers["Location"] = "/api/agent/runs/" + snap["runId"]
    return snap


@router.get("/runs/{id}")
async def get_run(request: Request, id: UUID):
    svc, p = await actor(request)
    return await svc.owned(p, id)


@router.post("/runs/{id}/cancel")
async def cancel(request: Request, id: UUID):
    svc, p = await actor(request)
    await svc.owned(p, id)
    return await svc.ledger.stop(p.owner, str(id), cancel=True)


@router.get("/runs/{id}/evidence/{evidenceId}")
async def evidence(request: Request, id: UUID, evidenceId: str):
    svc, p = await actor(request)
    row = await svc.record(p, id)
    for fact in row["evidence"]:
        if fact["id"] == evidenceId:
            empty = dict.fromkeys(
                (
                    "analysis",
                    "comments",
                    "data",
                    "feedback",
                    "lookup",
                    "reportCheckpoint",
                    "transcript",
                    "videoContent",
                )
            )
            return {**empty, **fact}
    raise AgentError("RESULT_NOT_FOUND", 404)


@router.get("/runs/{id}/events")
async def events(request: Request, id: UUID, after: int = Header(0, alias="Last-Event-ID")):
    svc, p = await actor(request)
    first = await svc.record(p, id)
    if after < 0 or after > len(first["events"]):
        raise AgentError("INVALID_CURSOR")
    if svc.streams.locked():
        raise AgentError("CAPACITY_EXCEEDED", 429)
    svc.reconnect(p, first)
    await svc.streams.acquire()

    async def send():
        try:
            row, cursor = first, after
            async with asyncio.timeout(60):
                while True:
                    for evt in row["events"][cursor:]:
                        cursor = evt["sequence"]
                        data = json.dumps(evt, ensure_ascii=False, separators=(",", ":"))
                        yield f"id:{cursor}\nevent:{evt['type']}\ndata:{data}\n\n"
                    if row["snapshot"]["status"] not in ACTIVE:
                        return
                    await asyncio.sleep(0.1)
                    # Recheck authorization before newly committed answers are sent.
                    row = await svc.record(p, id)
                    if svc.bridge.base_url and len(row["events"]) > cursor:
                        renewed = await svc.authenticate(request)
                        if renewed.owner != p.owner:
                            return
        except (TimeoutError, AgentError):
            return
        finally:
            svc.streams.release()

    return StreamingResponse(send(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})


@router.get("/sessions/{id}/messages")
async def messages(request: Request, id: UUID, before: int = 2**63 - 1):
    svc, p = await actor(request)
    seq = await svc.store.get(p.owner, "sessions", str(id))
    if not seq:
        raise AgentError("SESSION_NOT_FOUND", 404)
    values = []
    # Turn n begins at sequence 2n-1. Do not authorize a newer turn outside this page.
    runs = seq["runs"]
    for turn in range(min(len(runs), before // 2), 0, -1):
        row = await svc.record(p, runs[turn - 1])
        if row["snapshot"]["sessionId"] != str(id) or row["snapshot"]["turnSeq"] != turn:
            raise AgentError("STORAGE_CORRUPT")
        values = [m for m in row["messages"] if m["sequence"] < before] + values
        if len(values) >= 50:
            break
    return values[-50:]


@router.delete("/sessions/{id}", status_code=202)
async def delete(request: Request, id: UUID):
    svc, p = await actor(request)
    await svc.ledger.delete_session(p.owner, str(id))
    return Response(status_code=202)


@router.get("/runs/{id}/artifacts")
async def artifacts(request: Request, id: UUID):
    svc, p = await actor(request)
    await svc.owned(p, id)
    items = (await svc.store.get(p.owner, "artifacts", str(id)) or {}).get("items", [])
    return [{k: v for k, v in item.items() if k not in {"content", "_private"}} for item in items]


@router.get("/runs/{id}/artifacts/{artifact}")
async def artifact(request: Request, id: UUID, artifact: str):
    svc, p = await actor(request)
    entry = await svc.artifact(p, str(id), artifact)
    content = entry["content"]
    if not isinstance(content, str):
        return JSONResponse(content)
    media = "application/json" if entry.get("mediaType") == "application/json" else "text/plain"
    return Response(content, media_type=media)


@router.get("/models")
async def models(request: Request):
    svc, _ = await actor(request)
    return svc.registry.choices()


@router.get("/models/metadata")
async def metadata(request: Request):
    svc, _ = await actor(request)
    return await svc.registry.discovery.list(svc.registry)


@router.get("/traces/{traceId}")
@router.get("/traces/{traceId}/records")
async def traces(request: Request, traceId: str):
    svc, p = await actor(request)
    if not re.fullmatch("[0-9a-f]{32}", traceId):
        raise AgentError("INVALID_REQUEST")
    index = await svc.store.get(p.owner, "traces", traceId)
    if not index:
        raise AgentError("TRACE_NOT_FOUND", 404)
    row = await svc.record(p, index["id"])
    if row["snapshot"]["traceId"] != traceId:
        raise AgentError("TRACE_NOT_FOUND", 404)
    spans, _ = telemetry.render(row)
    if request.url.path.endswith("/records"):
        return [telemetry.record(span) for span in spans]
    return spans


@router.get("/runs/{runId}/trace-payloads/{spanId}/{direction}/{bytes}/{sha}")
async def details(request: Request, runId: UUID, spanId: str, direction: str, bytes: int, sha: str):
    svc, p = await actor(request)
    data = telemetry.detail(await svc.record(p, runId), spanId, direction, bytes, sha)
    return Response(data, media_type="application/json")


def build_app(settings=None, transport=None):
    @asynccontextmanager
    async def lifespan(app):
        svc = Service(settings or Settings.env(), transport)
        app.state.service = svc
        try:
            await svc.start()
            yield
        finally:
            await svc.close()

    api = FastAPI(title="EchoVideo Agent", version="0.9.0", lifespan=lifespan)
    for routes in (router, business.router, feedback.router, video.router, interaction.router, memory.router):
        api.include_router(routes, prefix="/api/agent")

    @api.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @api.exception_handler(AgentError)
    async def domain(request, exc):
        message = exc.code
        if exc.code == "FORBIDDEN" and request.url.path.endswith("/access"):
            message = "Only the video author may open the assistant"
        return JSONResponse({"code": exc.code, "message": message}, status_code=exc.status)

    @api.exception_handler(RequestValidationError)
    async def validation(request, exc):
        return await domain(request, AgentError("INVALID_REQUEST"))

    @api.exception_handler(SQLAlchemyError)
    async def storage(request, exc):
        return await domain(request, AgentError("STORAGE_UNAVAILABLE", 503))

    @api.get("/health")
    async def health(request: Request):
        svc = request.app.state.service
        await svc.store.get("_", "health", "probe")
        if svc.watch.done():
            raise AgentError("STORAGE_UNAVAILABLE", 503)
        return dict(status="ok", mode="business" if svc.bridge.base_url else "demo", model=bool(svc.model))

    return api


app = build_app()
