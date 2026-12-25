"""Optional account router for the two Agent deployments. No mutation fallback.

The routing database has a single writer. Changes of writer require the
offline management command and a frozen account. Origins cannot come from HTTP.
"""

import argparse
import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from .app import app as contract
from .business import Business, _unique, valid_id
from .contracts import AgentError
from .ledger import fingerprint, stamp
from .store import Store

BASE = "/api/agent"
ENDPOINTS = [
    (op.upper(), re.compile(re.sub(r"\{[^}]+\}", r"[a-zA-Z0-9_:-]{1,200}", path)))
    for path, methods in contract.openapi()["paths"].items()
    if path.startswith(BASE + "/")
    for op in methods
    if op in {"get", "post", "delete", "patch", "put"}
]
FORWARD = {"accept", "content-type", "last-event-id", "idempotency-key", "if-none-match"}
RETURN = {
    "content-type",
    "content-security-policy",
    "content-disposition",
    "x-trace-id",
    "etag",
    "retry-after",
    "x-accel-buffering",
}
ROOT = "_rollout"
MAX_BODY = 2 * 1024 * 1024


def origin(url, path=False):
    u = urlsplit(url)
    if (
        not u.hostname
        or u.username
        or u.password
        or u.fragment
        or u.query
        or (u.path not in ("", "/") and not path)
        or not (u.scheme == "https" or u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1", "::1"))
    ):
        raise ValueError("Use a fixed HTTPS or loopback origin without credentials")
    return url.rstrip("/")


def account(tenant, user):
    if not re.fullmatch("[A-Za-z0-9_-]{1,64}", tenant) or not valid_id(user):
        raise ValueError("Invalid account")
    return fingerprint([tenant, user])


@dataclass(frozen=True)
class Config:
    database: str = field(repr=False)
    site: str
    java: str
    python: str

    @classmethod
    def env(cls):
        data = cls(*(os.environ["ECHO_ROUTER_" + k] for k in ("DATABASE", "SITE", "JAVA", "PYTHON")))
        data.validate()
        return data

    def validate(self):
        url = make_url(self.database)
        if (
            url.drivername not in {"sqlite+aiosqlite", "mysql+asyncmy"}
            or not url.database
            or url.database == ":memory:"
            or url.database.startswith("file:")
            or url.drivername == "sqlite+aiosqlite"
            and url.query
        ):
            raise ValueError("Provide a dedicated persistent routing database")
        origin(self.site, True)
        if origin(self.java) == origin(self.python):
            raise ValueError("Use separate origins")


def resource(kind, value):
    if kind == "traces":
        if not re.fullmatch("[a-f0-9]{32}", value):
            raise ValueError("Invalid traceId")
        return "traces/" + value
    if kind not in {"runs", "sessions", "notes"}:
        raise ValueError("Unsupported resource")
    return kind + "/" + str(UUID(value))


def addresses(path, body):
    parts = path[len(BASE) + 1 :].split("/")
    try:
        if parts[0] in ("runs", "sessions", "traces") and len(parts) > 1:
            return [resource(parts[0], parts[1])]
        if parts[0] == "videos" and len(parts) >= 4 and parts[2] == "notes":
            return [resource("notes", parts[3])]
        if path == BASE + "/runs":
            payload = json.loads(body, object_pairs_hook=_unique)
            return [
                resource(kind, payload[key])
                for key, kind in (("sessionId", "sessions"), ("replyToRunId", "runs"))
                if payload.get(key) is not None
            ]
    except (TypeError, AttributeError, ValueError, RecursionError):
        raise AgentError("INVALID_REQUEST") from None
    return []


def initial():
    return dict(writer="java", epoch=1, frozen=False, mutations=0)


class Routes:
    def __init__(self, config):
        config.validate()
        self.config = config
        self.store = Store(config.database)

    async def open(self):
        await self.store.start()
        mark = {"identity": fingerprint([self.config.site, self.config.java, self.config.python])}
        async with self.store.transaction() as tx:
            if await tx.get("_", "schema", "site") is not None:
                raise ValueError("Agent data and routing data must be separate")
            existing = await tx.get(ROOT, "schema", "origins")
            if existing is not None and existing != mark:
                raise ValueError("Origin binding changed")
            await tx.put(ROOT, "schema", "origins", mark)

    async def select(self, who, refs, attempt, key):
        write = attempt is not None
        async with self.store.transaction() as tx:
            pin = await tx.get(ROOT, "owners", who) or initial()
            if write and pin["frozen"]:
                raise AgentError("ACCOUNT_FROZEN", 409)
            writer = pin["writer"]
            if not write and refs:
                target = await tx.get(who, "resources", refs[0])
                origin_writer = target["writer"] if target else writer
                if pin["frozen"]:
                    return origin_writer, "ACCOUNT_FROZEN"
                if origin_writer != writer or (not target and pin["epoch"] > 1):
                    return origin_writer, "HISTORY_READ_ONLY"
                return origin_writer, None
            if write:
                for ref in refs:
                    record = await tx.get(who, "resources", ref)
                    if (record and record["writer"] != writer) or (not record and pin["epoch"] > 1):
                        raise AgentError("HISTORY_READ_ONLY", 409)
                if key:
                    k = fingerprint(key)
                    previous = await tx.get(who, "request_keys", k)
                    if previous and previous["writer"] != writer:
                        raise AgentError("REQUEST_BOUND_TO_PREVIOUS_WRITER", 409)
                    await tx.put(who, "request_keys", k, {"writer": writer})
                pin["mutations"] += 1
                # Bound before dispatch. A lost reply, crash or uncertain 5xx
                # must leave an explicit item for reconciliation at cutover.
                await tx.put(
                    who,
                    "pending",
                    attempt,
                    dict(
                        at=stamp(),
                        writer=writer,
                        sequence=pin["mutations"],
                        keyHash=fingerprint(key) if key else None,
                    ),
                )
            await tx.put(ROOT, "owners", who, pin)
            return writer, None

    async def record(self, who, writer, refs, attempt):
        async with self.store.transaction() as tx:
            for ref in refs:
                old = await tx.get(who, "resources", ref)
                if old and old["writer"] != writer:
                    raise AgentError("ROUTING_CONFLICT", 409)
                await tx.put(who, "resources", ref, {"writer": writer})
            await tx.delete(who, "pending", attempt)

    async def manage(self, who, action, manifest=None):
        # The CLI needs Store.start()'s exclusive writer lease. There is no
        # online admin route and the gateway cannot self-promote on a timeout.
        async with self.store.transaction() as tx:
            pin = await tx.get(ROOT, "owners", who) or initial()
            pending = await tx.scan(who, "pending")
            if action == "show":
                return {**pin, "pending": pending} if pending else pin
            if action in ("freeze", "thaw"):
                pin["frozen"] = action == "freeze"
            elif action == "transfer":
                data = manifest or {}
                if (
                    not pin["frozen"]
                    or data.get("account") != who
                    or data.get("source") != pin["writer"]
                    or data.get("target") != {"java": "python", "python": "java"}[pin["writer"]]
                ):
                    raise ValueError("Freeze the exact account and name both writers")
                if (
                    any(
                        type(data.get(k)) is not int or data[k] != v
                        for k, v in (
                            ("epoch", pin["epoch"]),
                            ("mutations", pin["mutations"]),
                            ("active", 0),
                            ("uncertain", 0),
                        )
                    )
                    or data.get("verified") is not True
                ):
                    raise ValueError("Stale or unverified reconciliation")
                if not isinstance(data.get("history"), list) or not isinstance(
                    data.get("idempotencyKeys"), list
                ):
                    raise ValueError("Supply resource and key inventories")
                if data.get("resolved", []) != sorted(pending):
                    raise ValueError("Reconcile every outstanding attempt before transfer")
                for attempt in pending:
                    await tx.delete(who, "pending", attempt)
                for key in data["idempotencyKeys"]:
                    if not isinstance(key, str) or not re.fullmatch("[a-zA-Z0-9_.:-]{1,128}", key):
                        raise ValueError("Invalid idempotency key")
                    await self._bind(tx, who, "request_keys", fingerprint(key), pin["writer"])
                for entry in data["history"]:
                    if not isinstance(entry, str):
                        raise ValueError("Invalid resource")
                    kind, ident = entry.split("/", 1)
                    await self._bind(tx, who, "resources", resource(kind, ident), pin["writer"])
                pin = dict(writer=data["target"], epoch=pin["epoch"] + 1, mutations=0, frozen=True)
            else:
                raise ValueError("Unknown action")
            await tx.put(ROOT, "owners", who, pin)
            await tx.put(
                who,
                "changes",
                str(uuid4()),
                dict(action=action, at=stamp(), pin=pin, digest=fingerprint(manifest)),
            )
            return pin

    async def _bind(self, tx, who, namespace, key, writer):
        old = await tx.get(who, namespace, key)
        if old and old["writer"] != writer:
            raise ValueError("Resource already belongs to the other service")
        await tx.put(who, namespace, key, {"writer": writer})


async def read_limited(stream, limit):
    data = bytearray()
    async for chunk in stream:
        if len(chunk) + len(data) > limit:
            raise AgentError("PAYLOAD_TOO_LARGE", 413)
        data.extend(chunk)
    return bytes(data)


async def require_terminal_replay(client, base, ref, authorization, blocked):
    # Subscribing to a live run can resume its worker. Only immutable terminal
    # runs are safe to replay, including on services predating this gateway.
    headers = {"authorization": authorization, "accept-encoding": "identity"}
    async with client.stream("GET", f"{base}{BASE}/{ref}", headers=headers) as response:
        if response.status_code in (401, 403, 404):
            code = {401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "RUN_NOT_FOUND"}
            raise AgentError(code[response.status_code], response.status_code)
        if response.status_code != 200:
            raise AgentError("ROUTING_UNAVAILABLE", 503)
        raw = await read_limited(response.aiter_bytes(), 32 * 1024 * 1024)
    client.cookies.clear()
    try:
        snap = json.loads(raw, object_pairs_hook=_unique)
        if resource("runs", snap["runId"]) != ref:
            raise ValueError
        status = snap["status"]
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise AgentError("INVALID_UPSTREAM_RUN", 502) from None
    if status not in ("SUCCEEDED", "FAILED", "CANCELLED", "NEEDS_INPUT"):
        raise AgentError(blocked, 409)


def factory():
    return build_router(Config.env())


def build_router(config, transport=None):
    table = Routes(config)

    @asynccontextmanager
    async def lifespan(_):
        try:
            await table.open()
            yield
        finally:
            await table.store.close()

    api = FastAPI(lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None)

    @api.exception_handler(AgentError)
    async def failure(_, exc):
        return JSONResponse(
            {"code": exc.code, "message": exc.code},
            status_code=exc.status,
            headers={"Cache-Control": "no-store"},
        )

    @api.api_route(BASE + "/{path:path}", methods=["GET", "POST", "DELETE", "PATCH", "PUT"])
    async def forward(request: Request):
        method = request.method
        path = request.scope["path"]
        if not any(method == m and expr.fullmatch(path) for m, expr in ENDPOINTS):
            raise AgentError("NOT_FOUND", 404)
        auth = request.headers.getlist("authorization")
        if len(auth) != 1 or not auth[0].startswith("Bearer "):
            raise AgentError("UNAUTHORIZED", 401)
        body = await read_limited(request.stream(), MAX_BODY)
        client = httpx.AsyncClient(
            transport=transport, follow_redirects=False, trust_env=False, timeout=httpx.Timeout(95, connect=4)
        )
        response = None
        streaming = False
        try:
            principal = await Business(config.site, client).principal(auth[0][7:])
            client.cookies.clear()
            who = account(principal.tenant, principal.user)
            refs = addresses(path, body)
            key = request.headers.get("idempotency-key")
            if len(request.headers.getlist("idempotency-key")) > 1 or (
                key is not None and not re.fullmatch("[A-Za-z0-9_.:-]{1,128}", key)
            ):
                raise AgentError("INVALID_REQUEST")
            # Polling an index or a notes job can renew a worker or expire state.
            # Only finalized note documents can be read from the previous service.
            poll = re.fullmatch(BASE + r"/videos/[^/]+/(?:index|notes(?:/[^/]+)?)", path)
            attempt = str(uuid4()) if method != "GET" or poll else None
            writer, blocked = await table.select(who, refs, attempt, key)
            base = origin(getattr(config, writer))
            events = path.endswith("/events")
            if events and blocked:
                await require_terminal_replay(client, base, refs[0], auth[0], blocked)
            headers = {k: v for k, v in request.headers.items() if k in FORWARD}
            headers.update({"authorization": auth[0], "accept-encoding": "identity"})
            url = httpx.URL(base + path).copy_with(query=request.scope["query_string"])
            req = client.build_request(method, url, headers=headers, content=body)
            response = await client.send(req, stream=True)
            if 300 <= response.status_code < 400 and response.status_code != 304:
                raise AgentError("UPSTREAM_REDIRECT_REJECTED", 502)
            result = {k: v for k, v in response.headers.items() if k in RETURN}
            result.update({"cache-control": "no-store", "x-content-type-options": "nosniff"})
            download = method == "GET" and (
                "/reports/" in path or "/artifacts/" in path or path.endswith("/document")
            )
            if response.status_code == 200 and (events or download):

                async def stream():
                    try:
                        async for chunk in response.aiter_bytes():
                            yield chunk
                    finally:
                        await response.aclose()
                        await client.aclose()

                if events:
                    result["x-accel-buffering"] = "no"
                streaming = True
                return StreamingResponse(stream(), headers=result)
            raw = await read_limited(response.aiter_bytes(), 32 * 1024 * 1024)
            resources = []
            if path == BASE + "/runs" and method == "POST" and response.status_code == 202:
                try:
                    data = json.loads(raw, object_pairs_hook=_unique)
                    resources = [
                        resource(kind, data[key])
                        for kind, key in (("runs", "runId"), ("sessions", "sessionId"), ("traces", "traceId"))
                    ]
                except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                    raise AgentError("INVALID_UPSTREAM_ADMISSION", 502) from None
                result["location"] = BASE + "/" + resources[0]
            if path.endswith("/notes") and response.status_code in {200, 202}:
                try:
                    job = json.loads(raw, object_pairs_hook=_unique)["jobId"]
                    if job is not None or method == "POST":
                        resources = [resource("notes", job)]
                except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                    raise AgentError("INVALID_UPSTREAM_ADMISSION", 502) from None
            if attempt and response.status_code < 500 and response.status_code not in (408, 425, 429):
                await table.record(who, writer, resources, attempt)
            return Response(raw, status_code=response.status_code, headers=result)
        except (httpx.HTTPError, SQLAlchemyError):
            raise AgentError("ROUTING_UNAVAILABLE", 503) from None
        finally:
            if not streaming:
                if response is not None:
                    await response.aclose()
                await client.aclose()

    return api


async def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("action", choices=["show", "freeze", "thaw", "transfer"])
    cli.add_argument("tenant")
    cli.add_argument("user")
    cli.add_argument("--manifest", type=Path)
    args = cli.parse_args()
    who = account(args.tenant, args.user)
    data = json.loads(args.manifest.read_text(), object_pairs_hook=_unique) if args.manifest else None
    routes = Routes(Config.env())
    try:
        await routes.open()
        pin = await routes.manage(who, args.action, data)
        print(json.dumps({"account": who, **pin}))
    finally:
        await routes.store.close()


if __name__ == "__main__":
    asyncio.run(main())
