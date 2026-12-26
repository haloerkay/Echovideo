"""Public Java-compatible HTTP surface for all-in-one and API processes."""

import hashlib
import re
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, FastAPI, Header, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from . import business, feedback, interaction, memory, telemetry, video
from .config import Settings
from .contracts import AgentError
from .http_errors import public_error
from .service import Service
from .sse_hub import RunEvents


class ErrorResponse(BaseModel):
    code: str
    message: str


class Page(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    videoId: str
    videoTitle: str | None = Field(default="", max_length=160)
    playbackMs: int | None = Field(None, ge=0, le=3600000)
    sourceVersion: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def check(self):
        self.videoTitle = self.videoTitle or ""
        if not business.valid_id(self.videoId) or business.java_length(self.videoTitle) > 160:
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
        if business.java_length(self.message) > 2000 or business.java_length(self.modelId or "") > 64:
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


@router.post(
    "/runs",
    status_code=202,
    responses={
        202: {
            "headers": {
                "Location": {"schema": {"type": "string", "format": "uri-reference"}},
                "X-Trace-ID": {"schema": {"type": "string", "pattern": "^[0-9a-f]{32}$"}},
            },
        }
    },
)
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


def _decimal(value, default):
    # Spring applies the default to missing and empty fields. Do not let
    # Pydantic coerce fractions or digit separators into a replay cursor.
    if value == "":
        return default
    if isinstance(value, str) and not re.fullmatch(r"[+-]?[0-9]+", value.strip(" \t")):
        raise ValueError
    return value


EventCursor = Annotated[
    int,
    BeforeValidator(lambda v: _decimal(v, 0)),
    Header(alias="Last-Event-ID", ge=-(2**63), le=2**63 - 1),
]
# Retain the historical Python page semantics for out-of-range integers.
MessageCursor = Annotated[int, BeforeValidator(lambda v: _decimal(v, 2**63 - 1))]


@router.get(
    "/runs/{id}/events",
    response_class=Response,
    responses={
        200: {
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
            "headers": {"X-Accel-Buffering": {"schema": {"type": "string", "const": "no"}}},
        }
    },
)
async def events(request: Request, id: UUID, after: EventCursor = 0):
    if len(request.headers.getlist("Last-Event-ID")) > 1:
        raise AgentError("INVALID_REQUEST")
    svc, p = await actor(request)
    return RunEvents(request, svc, p, str(id), after)


@router.get("/sessions/{id}/messages")
async def messages(request: Request, id: UUID, before: MessageCursor = 2**63 - 1):
    svc, p = await actor(request)
    if svc.store.normalized:
        return await svc.message_page(p, str(id), before)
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
    result = []
    for item in items:
        # Private objects are JSON-wrapped on disk. Their storage digest
        # describes different bytes from the authorized HTTP download.
        if "_private" in item:
            item = await svc.artifact(p, str(id), item["id"])
        body = _download(item).body
        result.append(
            {
                **{k: item[k] for k in ("id", "name", "mediaType", "evidenceId") if k in item},
                "artifactId": item["id"],
                "sizeBytes": len(body),
                "sha256": hashlib.sha256(body).hexdigest(),
            }
        )
    return result


@router.get(
    "/runs/{id}/artifacts/{artifact}",
    response_class=Response,
    responses={200: {"content": {"application/json": {}, "text/plain": {"schema": {"type": "string"}}}}},
)
async def artifact(request: Request, id: UUID, artifact: str):
    svc, p = await actor(request)
    return _download(await svc.artifact(p, str(id), artifact))


def _download(entry):
    # Only the /reports path serves HTML, with a restrictive CSP.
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


async def _trace_record(svc, principal, rid, expected=None):
    if not isinstance(rid, str) or not rid:
        raise AgentError("TRACE_NOT_FOUND", 404)
    row = await svc.record(principal, rid)
    snap = row["snapshot"]
    tid = snap.get("traceId")
    # Permission checks can suspend on business I/O. Confirm the owner-scoped
    # mapping still exists afterwards, including for a direct payload URL.
    if (
        snap.get("runId") != rid
        or not isinstance(tid, str)
        or not re.fullmatch("[0-9a-f]{32}", tid)
        or (expected is not None and expected != tid)
        or await svc.store.get(principal.owner, "traces", tid) != {"id": rid}
    ):
        raise AgentError("TRACE_NOT_FOUND", 404)
    return row


@router.get("/traces/{traceId}")
@router.get("/traces/{traceId}/records")
async def traces(request: Request, traceId: str):
    svc, p = await actor(request)
    if not re.fullmatch("[0-9a-f]{32}", traceId):
        raise AgentError("INVALID_REQUEST")
    index = await svc.store.get(p.owner, "traces", traceId)
    if not isinstance(index, dict):
        raise AgentError("TRACE_NOT_FOUND", 404)
    row = await _trace_record(svc, p, index.get("id"), traceId)
    spans, _ = telemetry.render(row)
    if request.url.path.endswith("/records"):
        return [telemetry.record(span) for span in spans]
    return spans


@router.get("/runs/{runId}/trace-payloads/{spanId}/{direction}/{bytes}/{sha}")
async def details(request: Request, runId: UUID, spanId: str, direction: str, bytes: int, sha: str):
    svc, p = await actor(request)
    data = telemetry.detail(await _trace_record(svc, p, str(runId)), spanId, direction, bytes, sha)
    return Response(data, media_type="application/json")


def build_app(settings=None, transport=None):
    @asynccontextmanager
    async def lifespan(app):
        config = settings or Settings.env()
        if config.process_role == "worker":
            raise ValueError("Use python -m echoagent.worker_runner for ECHO_PROCESS_ROLE=worker")
        svc = Service(config, transport)
        app.state.service = svc
        try:
            await svc.start()
            yield
        finally:
            await svc.close()

    # A 4XX schema suppresses FastAPI's implicit 422 in the generated client contract.
    api = FastAPI(
        title="EchoVideo Agent",
        version="0.9.0",
        lifespan=lifespan,
        responses={
            400: {"model": ErrorResponse, "description": "Invalid request or operation"},
            "4XX": {"model": ErrorResponse, "description": "Client error"},
        },
    )
    for routes in (router, business.router, feedback.router, video.router, interaction.router, memory.router):
        api.include_router(routes, prefix="/api/agent")

    @api.middleware("http")
    async def headers(request, call_next):
        # HarnessHttpTraceFilter covers errors and reads as well as POST.
        # A request correlation ID never grants access to a run trace.
        agent_route = request.url.path.startswith("/api/agent/")
        if agent_route:
            request.state.trace_id = uuid4().hex
        response = await call_next(request)
        if agent_route:
            response.headers.setdefault("X-Trace-ID", request.state.trace_id)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @api.exception_handler(AgentError)
    async def domain(request, exc):
        route = request.scope.get("route")
        status, body = public_error(exc, getattr(route, "path", ""))
        return JSONResponse(body, status_code=status)

    @api.exception_handler(RequestValidationError)
    async def validation(request, exc):
        return await domain(request, AgentError("INVALID_REQUEST"))

    @api.exception_handler(HTTPException)
    async def http_error(request, exc):
        # Malformed request bytes can fail before a Pydantic validator runs.
        if exc.status_code in (400, 422):
            return await validation(request, exc)
        return await http_exception_handler(request, exc)

    @api.exception_handler(SQLAlchemyError)
    async def storage(request, exc):
        return await domain(request, AgentError("STORAGE_UNAVAILABLE", 503))

    @api.get("/health")
    async def health(request: Request):
        svc = request.app.state.service
        await svc.store.get("_", "health", "probe")
        if (svc.watch is None and svc.settings.process_role != "api") or (
            svc.watch is not None and svc.watch.done()
        ):
            raise AgentError("STORAGE_UNAVAILABLE", 503)
        return dict(status="ok", mode="business" if svc.bridge.base_url else "demo", model=bool(svc.model))

    return api


app = build_app()
