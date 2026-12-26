"""Private loopback mTLS with ephemeral credentials, a real ledger and real fences."""

import asyncio
import json
import os
import secrets
import shutil
import ssl
import subprocess
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import httpx
import pytest
import test_storage_pooled_v9

from echoagent import worker_grants as grants
from echoagent.business import Business
from echoagent.config import Settings
from echoagent.contracts import AgentError, Principal
from echoagent.ledger import Ledger
from echoagent.service import Service
from echoagent.store import Store
from echoagent.worker_lease import WorkerLeases


def create_certificates(folder, executable):
    """Disposable dedicated CA, server and worker leaves for a private test directory."""
    conf = folder / "test.cnf"
    conf.write_text(
        "[req]\ndistinguished_name=subject\n[subject]\n[ca]\n"
        "basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n"
        "[api]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=digitalSignature\n"
        "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1\n"
        "[worker]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=digitalSignature\n"
        "extendedKeyUsage=clientAuth\n",
        encoding="ascii",
    )

    def run(*args):
        subprocess.run(
            [executable, *args],
            cwd=folder,
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=10,
            env={**os.environ, "OPENSSL_CONF": str(conf)},
        )

    req = "req -nodes -newkey ec -pkeyopt ec_paramgen_curve:P-256".split()
    run(
        *req,
        "-x509",
        "-days",
        "1",
        "-subj",
        "/CN=private-test-ca",
        "-extensions",
        "ca",
        "-keyout",
        "ca.key",
        "-out",
        "ca.pem",
    )
    for number, role in enumerate(("api", "worker"), 2):
        run(*req, "-new", "-subj", f"/CN={role}", "-keyout", f"{role}.key", "-out", f"{role}.csr")
        run(
            "x509",
            "-req",
            "-days",
            "1",
            "-in",
            f"{role}.csr",
            "-out",
            f"{role}.pem",
            "-CA",
            "ca.pem",
            "-CAkey",
            "ca.key",
            "-set_serial",
            str(number),
            "-extfile",
            conf.name,
            "-extensions",
            role,
        )
    (folder / "ca.key").unlink()


@pytest.fixture(scope="module")
def certificates():
    executable = shutil.which("openssl")
    if not executable:
        pytest.skip("No OpenSSL CLI for creating disposable test certificates")
    with TemporaryDirectory() as folder:
        root = Path(folder)
        create_certificates(root, executable)
        yield root


def config(role, certs):
    return Settings(
        storage_pooled=True,
        storage_normalized=True,
        database="mysql+asyncmy://localhost/offline",
        process_role=role,
        worker_tls_dir=str(certs),
        worker_leases=True,
        bridge_url="http://test",
    )


def expiry(seconds=60):
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()


@contextmanager
def denied():
    with pytest.raises(AgentError, match="^AUTH_CONTEXT_EXPIRED$") as exc:
        yield
    assert exc.value.status == 401


@pytest.fixture
async def pair(certificates):
    store = Store("sqlite+aiosqlite:///:memory:")
    await store.start()
    p = Principal("test", "32", secrets.token_urlsafe(40))
    state = SimpleNamespace(p=p, calls=0, status=200, user=p.user, validating=None)

    async def website(request):
        state.calls += 1
        assert not store.current_tx and request.url.path == "/internal/agent/principal"
        if request.headers["Authorization"] != f"Bearer {state.p.token}":
            return httpx.Response(401)
        if state.validating:
            await state.validating()
        return httpx.Response(state.status, json=dict(tenantId=p.tenant, userId=state.user))

    async with httpx.AsyncClient(transport=httpx.MockTransport(website)) as client:
        settings = config("api", certificates)
        leases = WorkerLeases(store, True)
        store.before_begin = leases.lock_owner
        store.before_commit = leases.fence_writes
        api = grants.Grants(SimpleNamespace(settings=settings, store=store, leases=leases))
        worker = grants.Grants(
            SimpleNamespace(
                settings=config("worker", certificates),
                store=store,
                leases=leases,
                bridge=Business(settings.bridge_url, client),
            )
        )
        ledger = Ledger(store, settings)
        ledger.grants = api
        try:
            await api.start()
            state.api, state.worker, state.store = api, worker, store
            state.leases, state.ledger = leases, ledger
            yield state
        finally:
            await worker.close()
            await api.close()
            assert not api._clients and not api._entries
            await store.close()


async def prepare(pair, kind="run"):
    if kind == "run":
        row, fresh = await pair.ledger.admit(pair.p, {"message": "private request"}, None)
        assert fresh
        job = row["snapshot"]["runId"]
    else:
        job = "index-1"
        async with pair.store.transaction() as tx:
            await pair.api.issue(tx, pair.p, kind, job, expiry())
    route = await pair.store.get(pair.p.owner, grants.ROUTES, job)
    claim = await pair.leases.claim(pair.p.owner, kind, job, "holder-1", 15)
    return claim, route


@pytest.mark.parametrize("role", ["api", "worker"])
def test_missing_tls_material_fails_closed_without_path(tmp_path, role):
    settings = config(role, tmp_path)
    with pytest.raises(ValueError, match="^Invalid ECHO_WORKER_TLS_DIR credentials$"):
        grants.Grants(SimpleNamespace(settings=settings))
    assert str(tmp_path) not in repr(settings)


@pytest.mark.parametrize("kind", ["run", "index"])
async def test_private_route_revalidation_takeover_and_terminal_cleanup(pair, kind, caplog):
    lease, route = await prepare(pair, kind)
    assert route.keys() == {"port", "ref", "kind"} and route["kind"] == kind and len(route["ref"]) == 64
    assert pair.api._server.sockets[0].getsockname() == ("127.0.0.1", route["port"])
    assert await pair.worker.receive(lease) == pair.p
    await pair.leases.release(lease)
    replacement = await pair.leases.claim(lease.owner, kind, lease.job_id, "next", 15)
    assert replacement.fence_token == lease.fence_token + 1
    with denied():
        await pair.worker.receive(lease)
    assert await pair.worker.receive(replacement) == pair.p
    if kind == "run":
        await pair.ledger.stop(lease.owner, lease.job_id, cancel=True)
        assert await pair.store.get(lease.owner, grants.ROUTES, lease.job_id) is None
    else:
        await pair.store.delete(lease.owner, grants.ROUTES, lease.job_id)
    with denied():
        await pair.worker.receive(replacement)
    assert pair.calls == 2
    assert pair.p.token not in repr(pair.api._entries) + caplog.text + json.dumps(route)
    assert pair.p.token not in json.dumps(await pair.store.scan(lease.owner, "runs"))


@pytest.mark.parametrize("failure", ["401", "switched", "route_lost", "lease_lost", "transport"])
async def test_website_is_authoritative_and_lease_is_rechecked_after_network(pair, failure, caplog):
    lease, _ = await prepare(pair)

    async def invalidate():
        if failure == "route_lost":
            await pair.store.delete(lease.owner, grants.ROUTES, lease.job_id)
        elif failure == "lease_lost":
            await pair.leases.release(lease)
        elif failure == "transport":
            raise ValueError(pair.p.token)

    pair.validating = invalidate
    if failure == "401":
        pair.status = 401
    elif failure == "switched":
        pair.user = "49"
    with denied():
        await pair.worker.receive(lease)
    assert pair.calls == 1 and pair.p.token not in caplog.text


@pytest.mark.parametrize("field", ["holder_id", "fence_token", "claim_id", "owner", "kind", "job_id"])
async def test_claim_must_match_every_field(pair, field):
    lease, _ = await prepare(pair)
    wrong = replace(lease, **{field: 99 if field == "fence_token" else "different"})
    with denied():
        await pair.worker.receive(wrong)
    assert pair.calls == 0


@pytest.mark.parametrize("fault", ["release", "ref", "close", "shutdown", "discard"])
async def test_api_rechecks_route_and_fence_after_worker_lookup(pair, monkeypatch, fault):
    lease, route = await prepare(pair)
    exchange = pair.worker._exchange

    async def changed(current, claim):
        if fault == "release":
            await pair.leases.release(claim)
        elif fault == "ref":
            await pair.store.put(claim.owner, grants.ROUTES, claim.job_id, {**route, "ref": "0" * 64})
        elif fault == "shutdown":
            await pair.api.close()
        elif fault == "discard":
            pair.api._remove(current["ref"])
        else:
            await pair.ledger.stop(claim.owner, claim.job_id, cancel=True)
        return await exchange(current, claim)

    monkeypatch.setattr(pair.worker, "_exchange", changed)
    with denied():
        await pair.worker.receive(lease)
    assert pair.calls == 0


@pytest.mark.parametrize(
    "invalid",
    [
        {"port": True},
        {"port": 0},
        {"port": 66000},
        {"ref": ""},
        {"ref": "not-a-reference"},
        {"host": "example.invalid"},
        {"kind": "other"},
        {"port": None},
        {"ref": None},
    ],
)
async def test_invalid_routing_metadata_never_connects(pair, monkeypatch, invalid):
    lease, route = await prepare(pair)
    await pair.store.put(lease.owner, grants.ROUTES, lease.job_id, {**route, **invalid})

    async def unexpected(*args, **kwargs):
        pytest.fail("invalid route should never be dereferenced")

    monkeypatch.setattr(asyncio, "open_connection", unexpected)
    with denied():
        await pair.worker.receive(lease)
    assert pair.calls == 0


async def test_mutual_tls_client_certificate_required(pair, certificates):
    lease, _ = await prepare(pair)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=certificates / "ca.pem")
    pair.worker._context = context
    with denied():
        await pair.worker.receive(lease)
    assert pair.calls == 0


async def test_worker_does_not_accept_untrusted_api(pair):
    lease, _ = await prepare(pair)
    pair.worker._context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    with denied():
        await pair.worker.receive(lease)
    assert pair.calls == 0


async def test_bounded_grants_rollback_expiry_and_shutdown(pair, monkeypatch):
    monkeypatch.setattr(grants, "MAX_GRANTS", 1)
    with pytest.raises(RuntimeError):
        async with pair.store.transaction() as tx:
            await pair.api.issue(tx, pair.p, "run", "failed", expiry())
            raise RuntimeError()
    assert not pair.api._entries
    assert not await pair.store.scan(pair.p.owner, grants.ROUTES)
    with denied():
        async with pair.store.transaction() as tx:
            await pair.api.issue(tx, pair.p, "run", "too-late", expiry(-1))
    async with pair.store.transaction() as tx:
        await pair.api.issue(tx, pair.p, "run", "valid", expiry(0.4))
    with pytest.raises(AgentError, match="CAPACITY_EXCEEDED"):
        async with pair.store.transaction() as tx:
            await pair.api.issue(tx, pair.p, "index", "overflow", expiry())
    async with asyncio.timeout(3):
        while pair.api._entries:
            await asyncio.sleep(0.02)
    lease = await pair.leases.claim(pair.p.owner, "run", "valid", "holder", 15)
    with denied():
        await pair.worker.receive(lease)
    assert pair.calls == 0
    await pair.api.close()
    with denied():
        async with pair.store.transaction() as tx:
            await pair.api.issue(tx, pair.p, "run", "after-close", expiry())


@pytest.mark.parametrize("invalid", ["invalid", "2030-12-01T12:00:00", None])
async def test_invalid_deadline_never_issues_grant(pair, invalid):
    with denied():
        async with pair.store.transaction() as tx:
            await pair.api.issue(tx, pair.p, "run", "job-1", invalid)
    assert not pair.api._entries and not await pair.store.scan(pair.p.owner, grants.ROUTES)


@pytest.mark.parametrize("payload", [b"{\n", b"[]\n", b"x" * 3000 + b"\n", b""])
async def test_invalid_or_idle_authenticated_request_has_no_reply(pair, payload, monkeypatch):
    _, route = await prepare(pair)
    monkeypatch.setattr(grants, "IO_SECONDS", 0.5)
    reader, writer = await asyncio.open_connection(
        "127.0.0.1",
        route["port"],
        ssl=pair.worker._context,
        server_hostname="127.0.0.1",
        ssl_handshake_timeout=3,
    )
    try:
        writer.write(payload)
        await writer.drain()
        assert await asyncio.wait_for(reader.read(), 3) == b""
    finally:
        writer.close()
        await writer.wait_closed()
    assert not pair.api._clients and not pair.calls


async def test_no_extra_connections_at_capacity_then_recover(pair, monkeypatch):
    lease, _ = await prepare(pair)
    with monkeypatch.context() as patch:
        patch.setattr(grants, "MAX_CLIENTS", 0)
        with denied():
            await pair.worker.receive(lease)
    assert not pair.api._clients and not pair.calls
    assert await pair.worker.receive(lease) == pair.p


async def test_renewal_invalidates_old_route_even_during_revalidation(pair):
    lease, old = await prepare(pair)
    replacement = replace(pair.p, token=secrets.token_urlsafe(40))

    async def renew():
        async with pair.store.transaction() as tx:
            await pair.api.issue(tx, replacement, lease.kind, lease.job_id, expiry())

    pair.validating = renew
    with denied():
        await pair.worker.receive(lease)
    updated = await pair.store.get(lease.owner, grants.ROUTES, lease.job_id)
    assert old["ref"] != updated["ref"]
    pair.validating = None
    pair.p = replacement
    assert await pair.worker.receive(lease) == replacement


private_database = test_storage_pooled_v9.private_database


async def test_website_service_role_handoff(private_database, certificates):
    """ECHO_TEST_STORAGE_MYSQL_HOME exercises two independent service pools."""
    pooled = private_database != Settings.database
    token = secrets.token_urlsafe(32)
    paths = []

    async def website(req):
        if req.headers["Authorization"] != f"Bearer {token}":
            return httpx.Response(401)
        path = req.url.path.rsplit("/", 1)[-1]
        paths.append(path)
        if path == "principal":
            return httpx.Response(200, json=dict(tenantId="test", userId="26"))
        if path == "authorize":
            return httpx.Response(200, json=dict(videoIds=[1001]))
        assert path == "metrics"
        return httpx.Response(
            200,
            json={
                **dict(req.url.params),
                "value": 73,
                "timezone": "Asia/Shanghai",
                "demo": False,
                "complete": True,
                "dataAsOf": "2026-01-01T12:00:00Z",
                "metricVersion": "bullet-retained-created-v1",
                "source": "mysql:bullet:retained-persisted-v1",
            },
        )

    def service(role):
        if pooled:
            settings = replace(config(role, certificates), database=private_database)
        else:
            settings = Settings(storage_normalized=True, worker_leases=True, bridge_url="http://test")
        return Service(settings, httpx.MockTransport(website))

    api = service("api")
    worker = service("worker") if pooled else api
    try:
        await api.start()
        p = await api.bridge.principal(token)
        snap = await api.create(p, {"message": "视频1001昨天有多少条弹幕？"}, "private-key")
        rid = snap["runId"]
        if pooled:
            route = await api.store.get(p.owner, grants.ROUTES, rid)
            assert route.keys() == {"port", "ref", "kind"} and token not in json.dumps(route)
            assert not api.inflight and api.watch is None
            await worker.start()
        else:
            assert api.grants is None
        async with asyncio.timeout(15):
            while True:
                row = await api.store.get(p.owner, "runs", rid)
                if row["events"][-1]["type"] == "DONE":
                    break
                await asyncio.sleep(0.05)
        assert row["snapshot"]["status"] == "SUCCEEDED", row["snapshot"]["errorCode"]
        assert "73" in row["snapshot"]["answer"]["text"]
        assert paths.count("metrics") == 1 and paths.count("principal") == (2 if pooled else 1)
        assert token not in json.dumps(row) and not await api.store.scan(p.owner, grants.ROUTES)
    finally:
        if pooled:
            await worker.close()
        await api.close()
