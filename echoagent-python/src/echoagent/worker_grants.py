"""Same-host, mTLS-only delegation from a live API to a fenced worker.

The database holds routing metadata only. The issuing API must still be running,
and a subsequent holder must prove its own claim even for the same job.
"""

import asyncio
import json
import re
import secrets
import ssl
from contextlib import suppress
from contextvars import Context
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from .contracts import AgentError, Principal
from .worker_lease import Lease

ROUTES = "worker_routes"
LOOPBACK = "127.0.0.1"
MAX_GRANTS = 4096
MAX_CLIENTS = 64
IO_SECONDS = 2
REQUEST_LIMIT = 2048
TOKEN_LIMIT = 8192


def _require(condition):
    if not condition:
        raise AgentError("AUTH_CONTEXT_EXPIRED", 401)


def _tls(settings):
    role = settings.process_role
    _require(role in ("api", "worker") and settings.worker_tls_dir)
    try:
        root = Path(settings.worker_tls_dir)
        # Dedicated trust roots only. Never enable environment-based TLS key logging.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if role == "api" else ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_verify_locations(cafile=root / "ca.pem")
        context.load_cert_chain(root / f"{role}.pem", root / f"{role}.key", password=b"")
        return context
    except (ValueError, TypeError, OSError):
        raise ValueError("Invalid ECHO_WORKER_TLS_DIR credentials") from None


@dataclass(frozen=True)
class _Grant:
    principal: Principal = field(repr=False)
    kind: str
    job_id: str
    deadline: datetime
    timer: asyncio.TimerHandle = field(repr=False)
    last_fence: int = 0


async def _close(writer):
    writer.close()
    with suppress(TimeoutError, OSError):
        async with asyncio.timeout(0.5):
            await writer.wait_closed()


class Grants:
    def __init__(self, svc):
        self.svc = svc
        self._context = _tls(svc.settings)
        self._server = None
        self._entries = {}
        self._clients = set()
        self._closed = False

    async def start(self):
        _require(self.svc.settings.process_role == "api" and self._server is None and not self._closed)
        self._server = await asyncio.start_server(
            self._handle,
            LOOPBACK,
            0,
            ssl=self._context,
            ssl_handshake_timeout=IO_SECONDS,
            ssl_shutdown_timeout=0.5,
            limit=REQUEST_LIMIT,
            backlog=MAX_CLIENTS,
        )

    def _remove(self, ref):
        if entry := self._entries.pop(ref, None):
            entry.timer.cancel()

    async def close(self):
        self._closed = True
        if self._server:
            self._server.close()
            for task in self._clients:
                task.cancel()
            await asyncio.gather(*self._clients, return_exceptions=True)
            await self._server.wait_closed()
            self._server = None
        for ref in list(self._entries):
            self._remove(ref)

    def _route(self, kind, ref):
        _require(self._server and self._server.is_serving())
        return dict(port=self._server.sockets[0].getsockname()[1], ref=ref, kind=kind)

    async def issue(self, tx, p, kind, job_id, deadline):
        _require(
            self.svc.store.owns(tx)
            and kind in ("run", "index")
            and isinstance(job_id, str)
            and job_id
            and isinstance(p, Principal)
            and isinstance(p.token, str)
            and re.fullmatch(r"[!-~]{1,8192}", p.token)
        )
        try:
            until = datetime.fromisoformat(deadline)
            ttl = (until - datetime.now(UTC)).total_seconds()
        except (ValueError, TypeError):
            raise AgentError("AUTH_CONTEXT_EXPIRED", 401) from None
        _require(ttl > 0)
        if len(self._entries) >= MAX_GRANTS:
            raise AgentError("CAPACITY_EXCEEDED", 429)
        ref = secrets.token_hex(32)
        route = self._route(kind, ref)
        # Register before COMMIT can make the route visible. A failed admission
        # (including a deadlock retry) must not consume the cache until expiry.
        timer = asyncio.get_running_loop().call_later(ttl, self._remove, ref, context=Context())
        self._entries[ref] = _Grant(p, kind, job_id, until, timer)
        tx.on_rollback(lambda: self._remove(ref))
        await tx.put(p.owner, ROUTES, job_id, route)

    async def _checked_route(self, lease, expected=None):
        async with self.svc.store.transaction() as tx:
            route = await tx.get(lease.owner, ROUTES, lease.job_id)
            _require(
                isinstance(route, dict)
                and route.keys() == {"ref", "kind", "port"}
                and route["kind"] == lease.kind
                and route["kind"] in ("run", "index")
                and type(route["port"]) is int
                and 1024 <= route["port"] <= 65535
                and isinstance(route["ref"], str)
                and re.fullmatch(r"[0-9a-f]{64}", route["ref"])
                and (expected is None or route == expected)
            )
            await self.svc.leases.assert_fence(tx, lease)
            return route

    async def _handle(self, reader, writer):
        task = asyncio.current_task()
        if self._closed or len(self._clients) >= MAX_CLIENTS:
            writer.close()
            return
        self._clients.add(task)
        try:
            async with asyncio.timeout(IO_SECONDS):
                fields = json.loads(await reader.readuntil(b"\n"))
                _require(isinstance(fields, list) and len(fields) == 4)
                ref, holder, token, claim = fields
                entry = self._entries[ref]
                # Identity, kind and job are taken exclusively from the API's
                # in-memory grant. The worker cannot substitute another owner.
                lease = Lease(entry.principal.owner, entry.kind, entry.job_id, holder, token, claim, 0)
                await self._checked_route(lease, self._route(entry.kind, ref))
                _require(
                    not self._closed
                    and self._entries.get(ref) is entry
                    and token > entry.last_fence
                    and datetime.now(UTC) < entry.deadline
                )
                # Consume before write, with no intervening await. A lost
                # response cannot authorize a second transfer for this claim.
                # A takeover proves a new, strictly greater fence in SQL.
                self._entries[ref] = replace(entry, last_fence=token)
                writer.write(entry.principal.token.encode("ascii") + b"\n")
                await writer.drain()
        except Exception:
            # Invalid requests, lost leases and shutdown produce no reply body.
            pass
        finally:
            self._clients.discard(task)
            await _close(writer)

    async def _exchange(self, route, lease):
        payload = json.dumps([route["ref"], lease.holder_id, lease.fence_token, lease.claim_id]).encode(
            "ascii"
        )
        _require(len(payload) <= REQUEST_LIMIT)
        reader, writer = await asyncio.open_connection(
            LOOPBACK,
            route["port"],
            ssl=self._context,
            server_hostname=LOOPBACK,
            ssl_handshake_timeout=IO_SECONDS,
            ssl_shutdown_timeout=0.5,
            limit=TOKEN_LIMIT,
        )
        try:
            writer.write(payload + b"\n")
            await writer.drain()
            token = (await reader.readuntil(b"\n"))[:-1].decode("ascii")
            _require(re.fullmatch(r"[!-~]{1,8192}", token))
            return token
        finally:
            await _close(writer)

    async def receive(self, lease):
        try:
            _require(self.svc.settings.process_role == "worker" and not self._closed)
            async with asyncio.timeout(2 * IO_SECONDS):
                route = await self._checked_route(lease)
                token = await self._exchange(route, lease)
            # Revalidate with the website outside SQL. Account switching, expiry
            # and cancellation while the principal request is in flight all fail closed.
            p = await self.svc.bridge.principal(token)
            _require(not self._closed and p.owner == lease.owner)
            await self._checked_route(lease, route)
            return p
        except Exception:
            raise AgentError("AUTH_CONTEXT_EXPIRED", 401) from None
