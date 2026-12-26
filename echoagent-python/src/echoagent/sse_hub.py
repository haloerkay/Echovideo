"""Wake local SSE readers after commit. Only the ledger supplies events."""

import asyncio
import json
from contextlib import contextmanager

from fastapi.responses import StreamingResponse
from sqlalchemy.exc import SQLAlchemyError

from .contracts import AgentError
from .ledger import ACTIVE
from .message_visibility import guarded

RECHECK_SECONDS = 5
STREAM_SECONDS = 60
FINISH_GRACE_SECONDS = 1


class SSEHub:
    """One coalescing signal per connection, keyed by the authenticated owner and run."""

    remote = False

    def __init__(self):
        self._listeners = {}

    async def start(self):
        """The local broker needs no network connection."""

    async def close(self):
        """Network brokers stop their own reader/writer tasks here."""

    @staticmethod
    def _key(owner, rid):
        return owner, rid

    @contextmanager
    def subscribe(self, owner, rid):
        key = self._key(owner, rid)
        wake = asyncio.Event()
        listeners = self._listeners.setdefault(key, set())
        listeners.add(wake)
        try:
            yield wake
        finally:
            listeners.remove(wake)
            if not listeners:
                del self._listeners[key]

    def notify(self, owner, rid):
        self._wake(self._key(owner, rid))

    def _wake(self, key):
        for wake in self._listeners.get(key, ()):
            wake.set()


class RunEvents(StreamingResponse):
    def __init__(self, request, svc, principal, rid, after):
        self.request, self.svc, self.principal = request, svc, principal
        self.rid, self.after = rid, after
        super().__init__(self._events(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    async def __call__(self, scope, receive, send):
        # Own capacity for the whole ASGI response, including failures sending headers
        # before the async iterator has ever been entered.
        svc, p = self.svc, self.principal
        if svc.streams.locked():
            raise AgentError("CAPACITY_EXCEEDED", 429)
        async with svc.streams:
            with svc.sse.subscribe(p.owner, self.rid) as self.wake:
                self.first = await svc.stream_page(p, self.rid, self.after)
                svc.reconnect(p, self.first)
                self.deadline = asyncio.get_running_loop().time() + STREAM_SECONDS

                async def bounded_send(packet):
                    # Include backpressure on headers, chunks and the last empty body.
                    # A timeout inside the iterator alone cannot bound ASGI send().
                    final = packet["type"] == "http.response.body" and not packet.get("more_body")
                    deadline = self.deadline + FINISH_GRACE_SECONDS if final else self.deadline
                    async with asyncio.timeout_at(deadline):
                        await send(packet)

                # ASGI 2.4+ normally discovers disconnects on send. An idle run
                # may have nothing to send for the entire lifetime of the stream.
                try:
                    async with asyncio.TaskGroup() as group:
                        writer = group.create_task(self.stream_response(bounded_send))
                        reader = group.create_task(self.listen_for_disconnect(receive))
                        _, pending = await asyncio.wait((reader, writer), return_when=asyncio.FIRST_COMPLETED)
                        for task in pending:
                            task.cancel()
                except* (OSError, TimeoutError):
                    # Lost connection or a consumer that stopped reading.
                    pass

    async def _events(self):
        svc, p = self.svc, self.principal
        row, cursor = self.first, self.after
        try:
            while True:
                for index, evt in enumerate(row["events"]):
                    # The first frame follows an authorized read. A slow send
                    # can outlive that grant even within a single replay batch.
                    async with asyncio.timeout_at(self.deadline):
                        if svc.bridge.base_url and (index or row is self.first and guarded(row)):
                            p = await svc.authenticate(self.request)
                            if p.owner != self.principal.owner:
                                return
                            await svc.check_meta(p, row["meta"])
                        # The headers, too, may have waited for the client.
                        # Local revocation applies even without a website.
                        await svc.require_replay(p, row)
                    cursor = evt["sequence"]
                    # MySQL may reorder JSON keys. Preserve the Java Event
                    # record order and keep storage-only fields off the wire.
                    event = {k: evt[k] for k in ("sequence", "type", "data", "at") if k in evt}
                    data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                    yield f"id:{cursor}\nevent:{evt['type']}\ndata:{data}\n\n"
                caught_up = cursor == row["eventTail"]
                if caught_up and row["snapshot"]["status"] not in ACTIVE:
                    return
                async with asyncio.timeout_at(self.deadline):
                    if caught_up:
                        try:
                            async with asyncio.timeout(RECHECK_SECONDS):
                                await self.wake.wait()
                        except TimeoutError:
                            pass
                    # Clear *before* reading. A commit during the read or a slow
                    # send must still wake the next iteration.
                    self.wake.clear()
                    if svc.bridge.base_url or svc.sse.remote:
                        p = await svc.authenticate(self.request)
                        if p.owner != self.principal.owner:
                            return
                    row = await svc.stream_page(p, self.rid, cursor)
        except (TimeoutError, AgentError, SQLAlchemyError):
            # Headers are already sent. Do not synthesize a terminal event.
            return
