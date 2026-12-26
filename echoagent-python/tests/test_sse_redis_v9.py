"""RESP2 fan-out, real ledger replay, outages and role isolation."""

import asyncio
import hashlib
import os
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from test_sse_events_v6 import unpack

from echoagent import sse_broker as broker
from echoagent import sse_hub
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.ledger import event

RID = "db658ef9-312a-45bd-832c-4c77dffffc3f"
OWNER = "test-account:owner"


async def wait_until(check, timeout=4):
    async with asyncio.timeout(timeout):
        while not check():
            await asyncio.sleep(0.01)


def frame(*values):
    data = b"*%d\r\n" % len(values)
    for item in values:
        if isinstance(item, int):
            data += b":%d\r\n" % item
        else:
            data += b"$%d\r\n" % len(item) + item + b"\r\n"
    return data


class Loopback:
    """Small independent wire observer, only on an ephemeral loopback port."""

    def __init__(self):
        self.port = 0
        self.clients = set()
        self.listeners = set()
        self.handlers = set()
        self.commands = []
        self.hints = []
        self.auth = ()
        self.ignore = False
        self.delay = False
        self.drop_first = False
        self.release = asyncio.Event()

    @property
    def url(self):
        return f"redis://127.0.0.1:{self.port}"

    async def start(self):
        self.server = await asyncio.start_server(self.reply, "127.0.0.1", self.port)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()
        for client in list(self.clients):
            client.close()
        for task in list(self.handlers):
            task.cancel()
        await asyncio.gather(*self.handlers, return_exceptions=True)

    def push(self, data):
        for listener in self.listeners:
            listener.write(data)

    async def reply(self, reader, writer):
        self.clients.add(writer)
        task = asyncio.current_task()
        self.handlers.add(task)
        authenticated = not self.auth
        try:
            while line := await reader.readline():
                parts = []
                for _ in range(int(line[1:])):
                    length = int((await reader.readline())[1:])
                    parts.append((await reader.readexactly(length + 2))[:-2])
                command, *args = parts
                self.commands.append(command)
                if command == b"AUTH":
                    authenticated = tuple(args) == self.auth
                    writer.write(b"+OK\r\n" if authenticated else b"-WRONGPASS private-response\r\n")
                elif not authenticated:
                    writer.write(b"-NOAUTH\r\n")
                elif command == b"PING":
                    writer.write(frame(b"pong", b"") if writer in self.listeners else b"+PONG\r\n")
                elif command == b"SUBSCRIBE":
                    self.listeners.add(writer)
                    writer.write(frame(b"subscribe", args[0], 1))
                elif command == b"PUBLISH":
                    self.hints.append(args)
                    if self.drop_first:
                        self.drop_first = False
                        return
                    if not self.ignore:
                        self.push(frame(b"message", *args))
                    if self.delay:
                        await self.release.wait()
                    writer.write(b":%d\r\n" % len(self.listeners))
                else:
                    writer.write(b"-ERROR\r\n")
                await writer.drain()
        except (OSError, EOFError):
            pass
        finally:
            self.clients.discard(writer)
            self.listeners.discard(writer)
            writer.close()
            self.handlers.discard(task)


@pytest.fixture
async def relay(monkeypatch):
    monkeypatch.setattr(broker, "MIN_DELAY", 0.02)
    monkeypatch.setattr(broker, "MAX_DELAY", 0.12)
    server = Loopback()
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


@asynccontextmanager
async def running(url):
    value = broker.make_broker(url)
    await value.start()
    try:
        yield value
    finally:
        await value.close()
        assert not value._listeners
        if value.remote:
            assert not value.ready.is_set() and not value._tasks
            assert not value._pending and value._queue.empty()
            await asyncio.wait_for(value._queue.join(), 0.5)


@pytest.mark.parametrize("url", [None, ""])
async def test_empty_keeps_in_process_only(url, monkeypatch):
    network = AsyncMock(side_effect=AssertionError("unexpected network call"))
    monkeypatch.setattr(asyncio, "open_connection", network)
    async with running(url) as hub:
        assert type(hub) is sse_hub.SSEHub
        with hub.subscribe(OWNER, RID) as wake:
            hub.notify(OWNER, RID)
            assert wake.is_set()
    network.assert_not_called()


@pytest.mark.parametrize(
    "url",
    [
        "https://host",
        "redis://",
        "redis://host:0",
        "redis://host:-1",
        "redis://host:99999",
        "redis://host:",
        "redis://a:b@c@host",
        "redis://user@host",
        "redis://:@host",
        "redis://host/1",
        "redis://host/path",
        "redis://host?x=1",
        "redis://host#fragment",
        "redis://host \n",
        "redis://:x%00y@host",
        "redis://:x%0a@host",
        "redis://:bad%xy@host",
        "redis://:bad%z@host",
        "redis://[malformed",
        "redis://exa\\mple",
        "redis://:" + "a" * 513 + "@host",
        "redis://:" + "x" * 2049 + "@host",
        False,
        1,
    ],
)
def test_unsupported_or_ambiguous_settings_are_redacted(url):
    with pytest.raises(ValueError, match="^Invalid ECHO_SSE_REDIS_URL$"):
        broker.make_broker(url)
    with pytest.raises(ValueError, match="^Invalid ECHO_SSE_REDIS_URL$"):
        Settings(sse_redis_url=url)


def test_policy_and_registry_do_not_capture_credentials(monkeypatch):
    from echoagent.ledger import policy

    url = "rediss://alert:sample%40secret@[::1]:6380/0"
    monkeypatch.setenv("ECHO_SSE_REDIS_URL", url)
    conf = Settings.env()
    assert conf.sse_redis_url == url
    node = broker.make_broker(url)
    assert node._endpoint.tls and node._endpoint.host == "::1" and node._endpoint.port == 6380
    assert node._endpoint.auth == (b"alert", b"sample@secret")
    assert "secret" not in repr((conf, node._endpoint, node))
    assert policy(Settings(sse_redis_url=url), None, None, None) == policy(Settings(), None, None, None)


@pytest.mark.parametrize("user", ["", "notifier"])
async def test_exact_wire_contents_and_heartbeat(relay, monkeypatch, user):
    monkeypatch.setattr(broker, "HEARTBEAT_SECONDS", 0.04)
    relay.auth = ((user.encode(),) if user else ()) + (b"pass:@word",)
    url = f"redis://{user}:pass%3A%40word@127.0.0.1:{relay.port}/0"
    async with running(url) as writer, running(url) as reader:
        assert writer.ready.is_set() and reader.ready.is_set()
        with (
            reader.subscribe(OWNER, RID) as wake,
            reader.subscribe("other", RID) as other_owner,
            reader.subscribe(OWNER, "another") as other_id,
        ):
            writer.notify(OWNER, RID)
            await asyncio.wait_for(wake.wait(), 3)
            await wait_until(lambda: writer.published == 1 and relay.commands.count(b"PING") >= 5)
            assert not other_owner.is_set() and not other_id.is_set()
            assert reader.received == 1 and not writer.received
            assert relay.hints == [
                [b"echoagent:sse:v1", hashlib.sha256((OWNER + "\x00" + RID).encode()).digest()]
            ]
            assert relay.commands.count(b"AUTH") == 3
            assert relay.commands.count(b"SUBSCRIBE") == 2
            assert not writer.connection_errors and not reader.connection_errors


async def test_auth_failure_never_falls_back_to_unauthenticated_publish(relay, caplog):
    relay.auth = (b"not-a-match",)
    async with running(f"redis://:test-password@127.0.0.1:{relay.port}") as hub:
        with hub.subscribe(OWNER, RID) as local:
            hub.notify(OWNER, RID)
            assert local.is_set() and not hub.ready.is_set()
            await wait_until(lambda: hub.connection_errors >= 3)
            assert set(relay.commands) == {b"AUTH"} and not relay.hints
    assert "private-response" not in caplog.text and "test-password" not in caplog.text


async def test_nonblocking_bounded_coalescing_and_next_commit_during_ack(relay, monkeypatch):
    relay.delay = True
    monkeypatch.setattr(broker, "MAX_PENDING", 3)
    async with running(relay.url) as hub:
        for _ in range(50):
            hub.notify(OWNER, RID)
        assert hub._queue.qsize() == 1
        await wait_until(lambda: len(relay.hints) == 1)
        hub.notify(OWNER, RID)
        for i in range(5):
            hub.notify(OWNER, str(i))
        assert hub._queue.qsize() == len(hub._pending) == 3 and hub.dropped == 3
        relay.release.set()
        await wait_until(lambda: hub.published == 4)
        assert relay.hints[0] == relay.hints[1]
    assert not hub.connection_errors


async def test_publisher_reconnects_if_a_write_loses_its_ack(relay):
    relay.drop_first = True
    async with running(relay.url) as hub:
        hub.notify(OWNER, RID)
        await wait_until(lambda: hub.published == 1)
        assert hub.connection_errors == 1
        assert len(relay.hints) == 2 and relay.hints[0] == relay.hints[1]


@pytest.mark.parametrize(
    "bad",
    [
        b"*4\r\n",
        b"*3\r\n*9999\r\n",
        b"*3\r\n$99999999\r\n",
        b"*3\r\n$-1\r\n",
        b"*3\r\n$5\r\nwrong!!",
        b"*" + b"9" * 512,
        b"*3\r\n$7\r\nm",
        frame(b"message", b"another-channel", b"x" * 32),
        frame(b"message", broker.CHANNEL, b"x" * 65),
        frame(b"subscribe", broker.CHANNEL, 1),
        frame(b"pong", b"unexpected"),
        b"-NOAUTH\r\n",
    ],
)
async def test_invalid_partial_or_oversize_messages_are_bounded_and_reconnect(relay, monkeypatch, bad):
    monkeypatch.setattr(broker, "IO_SECONDS", 0.2)
    async with running(relay.url) as hub:
        relay.push(bad)
        await wait_until(lambda: hub.connection_errors >= 1)
        await asyncio.wait_for(hub.ready.wait(), 3)
        assert relay.commands.count(b"SUBSCRIBE") >= 2 and not hub.received


async def test_unsupported_worker_web_role_never_binds_sql():
    cfg = Settings(
        process_role="worker",
        storage_pooled=True,
        storage_normalized=True,
        database="mysql+asyncmy://localhost/offline",
        worker_leases=True,
    )
    app = build_app(cfg)
    with pytest.raises(ValueError, match="worker_runner"):
        async with app.router.lifespan_context(app):
            pytest.fail("started a web process for worker role")


@pytest.mark.parametrize("role,status", [("all", 503), ("api", 200)])
async def test_health_reflects_role_when_there_is_no_polling_task(role, status):
    app = build_app()
    app.state.service = SimpleNamespace(
        settings=SimpleNamespace(process_role=role),
        watch=None,
        store=SimpleNamespace(get=AsyncMock()),
        bridge=SimpleNamespace(base_url=None),
        model=None,
    )
    async with httpx.AsyncClient(base_url="http://test", transport=httpx.ASGITransport(app=app)) as client:
        assert (await client.get("/health")).status_code == status


@asynccontextmanager
async def agents(relay):
    """Separate publisher and subscriber, shared real ledger, complete ASGI path."""
    app = build_app(Settings(sse_redis_url=relay.url))
    async with (
        running(relay.url) as publisher,
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer demo"},
        ) as client,
    ):
        svc = app.state.service
        assert svc.sse.ready.is_set()
        # Emulate two DB participants; this process cannot locally signal the reader.
        svc.store.on_run_commit = publisher.notify
        p = await svc.bridge.principal("demo")
        # Don't let the admission hint arrive after a later subscription.
        relay.ignore = True
        row, _ = await svc.ledger.admit(p, {"message": "sse-private-message"}, None)
        rid = row["snapshot"]["runId"]
        await wait_until(lambda: publisher.published == 1)
        relay.ignore = False
        yield svc, p, rid, publisher, client, f"/api/agent/runs/{rid}/events"
        assert not svc.sse._listeners and svc.streams._value == 64


async def test_commit_only_notifies_after_successful_write(relay):
    async with agents(relay) as (svc, p, rid, publisher, client, path):
        with svc.sse.subscribe(p.owner, rid) as wake:
            with pytest.raises(RuntimeError):
                async with svc.store.transaction() as tx:
                    row = await tx.get(p.owner, "runs", rid)
                    event(row, "PROGRESS", {"stage": "rolled_back"})
                    await tx.put(p.owner, "runs", rid, row)
                    raise RuntimeError
            await asyncio.wait_for(publisher._queue.join(), 1)
            assert len(relay.hints) == publisher.published == 1 and not wake.is_set()
            async with svc.store.transaction() as tx:
                row = await tx.get(p.owner, "runs", rid)
                event(row, "PROGRESS", {"stage": "sse-private-stage"})
                await tx.put(p.owner, "runs", rid, row)
                await asyncio.wait_for(publisher._queue.join(), 1)
                assert len(relay.hints) == 1 and not wake.is_set()
            await asyncio.wait_for(wake.wait(), 3)
            assert [e["data"].get("stage") for e in (await svc.record(p, rid))["events"]][
                -1
            ] == "sse-private-stage"
        assert all(args == [broker.CHANNEL, svc.sse._key(p.owner, rid)] for args in relay.hints)


@pytest.mark.parametrize("mode", ["live", "missed", "duplicates", "disconnect"])
async def test_remote_delivery_replays_only_ledger_and_done_once(relay, monkeypatch, mode):
    monkeypatch.setattr(sse_hub, "RECHECK_SECONDS", 0.2 if mode in ("missed", "disconnect") else 60)
    async with agents(relay) as (svc, p, rid, publisher, client, path):
        ready = asyncio.Event()
        monkeypatch.setattr(svc, "reconnect", lambda *args: ready.set())
        async with asyncio.timeout(4), asyncio.TaskGroup() as group:
            watch = group.create_task(client.get(path))
            await ready.wait()
            if mode == "missed":
                relay.ignore = True
            elif mode == "disconnect":
                await relay.stop()
                await wait_until(lambda: not svc.sse.ready.is_set())
            await svc.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
            if mode == "duplicates":
                hint = relay.hints[0]
                # Repeated and out-of-order hints carry no sequence and no row data.
                relay.push(frame(b"message", *hint) * 3)
                relay.push(frame(b"message", broker.CHANNEL, b'{"type":"DONE"}'))
            await svc.ledger.stop(p.owner, rid, cancel=True)
            if mode == "duplicates":
                relay.push(frame(b"message", *hint) * 2)
        records = unpack(watch.result())
        assert records == (await svc.record(p, rid))["events"]
        assert [e["type"] for e in records] == ["PROGRESS", "PROGRESS", "ABORT", "DONE"]
        for cursor in range(len(records) + 1):
            assert unpack(await client.get(path, headers={"Last-Event-ID": str(cursor)})) == records[cursor:]


@pytest.mark.parametrize("mode", ["withdrawn", "switched", "account_scope", "disconnected"])
async def test_auth_recheck_before_every_remote_read_or_disconnect(relay, monkeypatch, mode):
    async with agents(relay) as (svc, p, rid, _, client, path):
        ready = asyncio.Event()
        other = await svc.bridge.principal("other")
        monkeypatch.setattr(svc, "reconnect", lambda *args: ready.set())

        async def authenticate(request):
            if ready.is_set():
                if mode == "withdrawn":
                    raise AgentError("UNAUTHORIZED", 401)
                if mode == "switched":
                    return other
            return p

        async def check_meta(actor, meta):
            if mode == "account_scope" and ready.is_set():
                raise AgentError("FORBIDDEN", 403)

        monkeypatch.setattr(svc, "authenticate", authenticate)
        monkeypatch.setattr(svc, "check_meta", check_meta)
        async with asyncio.timeout(4), asyncio.TaskGroup() as group:
            watch = group.create_task(client.get(path))
            await ready.wait()
            if mode == "disconnected":
                watch.cancel()
            else:
                await svc.ledger.stop(p.owner, rid, cancel=True)
        if mode == "disconnected":
            assert watch.cancelled()
        else:
            assert [e["type"] for e in unpack(watch.result())] == ["PROGRESS"]


@pytest.fixture
async def restartable(tmp_path, relay, monkeypatch):
    """Set ECHO_TEST_SSE_REDIS_SERVER to use a private real Redis with generated AUTH."""
    executable = os.environ.get("ECHO_TEST_SSE_REDIS_SERVER")
    if not executable:
        yield relay.url, relay.start, relay.stop
        return
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sessioncheck import check
    from sessioncheck.redis_probe import SessionRedis

    redis = SessionRedis(Path(executable), tmp_path, check.unused_port())

    async def start():
        await asyncio.to_thread(redis.start)

    async def stop():
        await asyncio.to_thread(redis.stop)

    try:
        await start()
        yield f"redis://:{redis.password}@127.0.0.1:{redis.port}", start, stop
    finally:
        try:
            await stop()
        finally:
            redis.config.unlink(missing_ok=True)
    assert redis.process is None


async def test_real_redis_restart_resubscribe_and_both_sockets(restartable, monkeypatch):
    url, start, stop = restartable
    monkeypatch.setattr(broker, "HEARTBEAT_SECONDS", 0.1)
    async with running(url) as writer, running(url) as reader:
        assert writer.ready.is_set() and reader.ready.is_set()
        with reader.subscribe(OWNER, RID) as wake, reader.subscribe("other", RID) as unrelated:
            await asyncio.sleep(0.3)
            assert reader.connection_errors == 0
            writer.notify(OWNER, RID)
            await asyncio.wait_for(wake.wait(), 3)
            await wait_until(lambda: writer.published == 1)
            assert reader.received == 1 and not unrelated.is_set()
            wake.clear()
            await stop()
            await wait_until(lambda: not reader.ready.is_set() and not writer.ready.is_set())
            await start()
            await asyncio.wait_for(reader.ready.wait(), 5)
            assert wake.is_set() and unrelated.is_set()
            wake.clear()
            unrelated.clear()
            writer.notify(OWNER, RID)
            await asyncio.wait_for(wake.wait(), 5)
            await wait_until(lambda: writer.published == 2)
            assert reader.received == 2 and not unrelated.is_set()
