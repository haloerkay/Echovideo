"""Optional RESP2 fan-out of post-commit hints. Redis is never an event log."""

import asyncio
import hashlib
import re
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from urllib.parse import unquote_to_bytes, urlsplit

from .sse_hub import SSEHub

CHANNEL = b"echoagent:sse:v1"
IO_SECONDS = 1.5
HEARTBEAT_SECONDS = 10
MIN_DELAY = 0.1
MAX_DELAY = 5
MAX_PENDING = 512
MAX_BULK = 64
MAX_HEADER = 64
HINT_SIZE = 32

# Cover DNS, EOF, socket shutdown, protocol errors and deadlines. No provider
# response, credential, address or exception text goes into logs or the ledger.
_FAILURES = (OSError, EOFError, ValueError)


@dataclass(frozen=True, slots=True)
class _Endpoint:
    host: str
    port: int
    tls: bool
    auth: tuple[bytes, ...] = field(repr=False)

    @classmethod
    def parse(cls, url):
        try:
            if (
                not isinstance(url, str)
                or len(url) > 2048
                or re.search(r"[\x00-\x20\x7f?#\\]|%(?![a-fA-F0-9]{2})", url)
            ):
                raise ValueError
            u = urlsplit(url)
            if (
                u.scheme not in ("redis", "rediss")
                or not u.hostname
                or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,253}", u.hostname)
                or u.path not in ("", "/", "/0")
                or u.netloc.endswith(":")
                or u.netloc.count("@") > 1
                or u.port == 0
                or ("@" in u.netloc and not u.password)
            ):
                raise ValueError
            # Pub/Sub is independent of Redis DB numbers. Accept only the
            # default DB to avoid implying that a DB selector isolates channels.
            auth = tuple(unquote_to_bytes(v) for v in (u.username, u.password) if v)
            if any(len(v) > 512 or re.search(rb"[\x00-\x1f\x7f]", v) for v in auth):
                raise ValueError
            return cls(u.hostname, u.port or 6379, u.scheme == "rediss", auth)
        except ValueError:
            raise ValueError("Invalid ECHO_SSE_REDIS_URL") from None


def _check(condition):
    if not condition:
        raise ValueError("Invalid Redis response")


async def _send(writer, *args):
    parts = [b"*%d\r\n" % len(args)]
    for item in args:
        parts.extend((b"$%d\r\n" % len(item), item, b"\r\n"))
    writer.writelines(parts)
    await writer.drain()


async def _line(reader):
    line = await reader.readline()
    _check(len(line) <= MAX_HEADER and line.endswith(b"\r\n"))
    return line[:-2]


async def _bulk(reader):
    line = await _line(reader)
    _check(re.fullmatch(rb"\$(?:0|[1-9][0-9]?)", line))
    length = int(line[1:])
    _check(length <= MAX_BULK)
    payload = await reader.readexactly(length + 2)
    _check(payload.endswith(b"\r\n"))
    return payload[:-2]


@asynccontextmanager
async def _connection(endpoint):
    writer = None
    try:
        async with asyncio.timeout(IO_SECONDS):
            reader, writer = await asyncio.open_connection(
                endpoint.host, endpoint.port, limit=MAX_HEADER, ssl=endpoint.tls
            )
            if endpoint.auth:
                await _send(writer, b"AUTH", *endpoint.auth)
                _check(await _line(reader) == b"+OK")
            await _send(writer, b"PING")
            _check(await _line(reader) == b"+PONG")
        yield reader, writer
    finally:
        if writer is not None:
            writer.close()
            with suppress(*_FAILURES):
                async with asyncio.timeout(0.25):
                    await writer.wait_closed()


class RedisBroker(SSEHub):
    """Separate subscriber and publisher sockets. One subscription per process."""

    remote = True

    def __init__(self, url):
        super().__init__()
        self._endpoint = _Endpoint.parse(url)
        self.ready = asyncio.Event()
        self._initial = asyncio.Event()
        self._tasks = ()
        self._queue = asyncio.Queue(maxsize=MAX_PENDING)
        self._pending = set()
        self.received = self.published = self.dropped = self.connection_errors = 0

    @staticmethod
    def _key(owner, rid):
        # Fixed-size opaque routing key only. No answer, tenant, credential,
        # request, run ID, cursor or ordering decision is sent over Pub/Sub.
        return hashlib.sha256(owner.encode() + b"\0" + rid.encode("ascii")).digest()

    async def start(self):
        if not self._tasks:
            self._initial.clear()
            self._tasks = (
                asyncio.create_task(self._subscriber(), name="sse-subscribe"),
                asyncio.create_task(self._publisher(), name="sse-publish"),
            )
        # Subscribe before serving requests when Redis is available. A failed
        # first attempt leaves local signals and bounded SQL rechecks active.
        await self._initial.wait()

    async def close(self):
        self._initial.set()
        if self._tasks:
            try:
                with suppress(TimeoutError):
                    async with asyncio.timeout(0.25):
                        await self._queue.join()
            finally:
                for task in self._tasks:
                    task.cancel()
                await asyncio.gather(*self._tasks, return_exceptions=True)
                self._tasks = ()
                self.ready.clear()
                while not self._queue.empty():
                    self._queue.get_nowait()
                    self._queue.task_done()
                self._pending.clear()

    def notify(self, owner, rid):
        """Synchronous post-commit hook. Backpressure must never delay SQL."""
        key = self._key(owner, rid)
        self._wake(key)
        if not self._tasks or key in self._pending:
            return
        if self._queue.full():
            self.dropped += 1
            return
        self._pending.add(key)
        self._queue.put_nowait(key)

    async def _publisher(self):
        delay = MIN_DELAY
        key = await self._queue.get()
        try:
            while True:
                try:
                    async with _connection(self._endpoint) as (reader, writer):
                        while True:
                            # A second commit during the network round trip
                            # must enqueue another hint even for the same run.
                            self._pending.discard(key)
                            async with asyncio.timeout(IO_SECONDS):
                                await _send(writer, b"PUBLISH", CHANNEL, key)
                                _check(re.fullmatch(rb":[0-9]{1,19}", await _line(reader)))
                            self.published += 1
                            delay = MIN_DELAY
                            self._queue.task_done()
                            key = None
                            key = await self._queue.get()
                except _FAILURES:
                    self.connection_errors += 1
                    await asyncio.sleep(delay)
                    delay = min(2 * delay, MAX_DELAY)
        finally:
            if key is not None:
                self._queue.task_done()

    async def _subscriber(self):
        delay = MIN_DELAY
        while True:
            joined = None
            try:
                async with _connection(self._endpoint) as (reader, writer):
                    async with asyncio.timeout(IO_SECONDS):
                        await _send(writer, b"SUBSCRIBE", CHANNEL)
                        _check(await _line(reader) == b"*3")
                        _check(await _bulk(reader) == b"subscribe")
                        _check(await _bulk(reader) == CHANNEL)
                        _check(await _line(reader) == b":1")
                    self.ready.set()
                    self._initial.set()
                    # Bridge the resubscription gap, even if no more commits follow.
                    for key in self._listeners:
                        self._wake(key)
                    joined = asyncio.get_running_loop().time()
                    await self._messages(reader, writer)
            except _FAILURES:
                self.connection_errors += 1
            finally:
                self.ready.clear()
                self._initial.set()
            if joined is not None and asyncio.get_running_loop().time() - joined >= HEARTBEAT_SECONDS:
                delay = MIN_DELAY
            await asyncio.sleep(delay)
            delay = min(delay * 2, MAX_DELAY)

    async def _messages(self, reader, writer):
        while True:
            # Wait for only the first byte when idle. A partial frame has
            # its own short deadline and must never be resumed as a new one.
            try:
                async with asyncio.timeout(HEARTBEAT_SECONDS):
                    first = await reader.readexactly(1)
            except TimeoutError:
                async with asyncio.timeout(IO_SECONDS):
                    await _send(writer, b"PING")
                    first = await reader.readexactly(1)
            async with asyncio.timeout(IO_SECONDS):
                size = first + await _line(reader)
                if size == b"*2":
                    _check(await _bulk(reader) == b"pong" and await _bulk(reader) == b"")
                    continue
                _check(size == b"*3" and await _bulk(reader) == b"message")
                _check(await _bulk(reader) == CHANNEL)
                key = await _bulk(reader)
                if len(key) == HINT_SIZE and key in self._listeners:
                    self.received += 1
                    self._wake(key)


def validate_url(url: str | None) -> None:
    if url is not None and url != "":
        _Endpoint.parse(url)


def make_broker(url: str | None) -> SSEHub:
    if url is None or url == "":
        return SSEHub()
    return RedisBroker(url)
