"""Fail-closed, loopback-only R9 probes with disposable MySQL, Redis, API and worker processes."""

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import UUID

import httpx
from multiprocess_scale import ROOT, benchmark, environment, private_mysql
from sessioncheck import check
from sessioncheck.redis_probe import SessionRedis

from echoagent.contracts import AgentError
from echoagent.sse_broker import CHANNEL
from echoagent.store import Store
from echoagent.worker_lease import Lease, WorkerLeases

BASE = "/api/agent/runs"
REPORT = {"message": "给视频1001做一份观众反馈报告"}
QUERY = {"message": "视频1001昨天有多少条弹幕？"}


def terminate(child):
    if child.poll() is None:
        child.kill()
    child.wait(timeout=15)


@contextmanager
def processes(root, db, broker):
    """Start the first API on a fresh schema before joining three more processes."""
    env = {
        **environment(),
        "ECHO_MODE": "demo",
        "ECHO_DATABASE": db,
        "ECHO_ALLOW_PUBLISH": "0",
        "ECHO_STORAGE_NORMALIZED": "1",
        "ECHO_STORAGE_POOLED": "1",
        "ECHO_WORKER_LEASES": "1",
        "ECHO_SSE_REDIS_URL": f"redis://:{broker.password}@127.0.0.1:{broker.port}",
    }
    (root / "isolated-demo").touch()
    children, addresses = {}, {}
    with ExitStack() as stack:
        for label in ("api1", "api2", "worker1", "worker2"):
            port = check.unused_port()
            if label.startswith("api"):
                addresses[label] = f"http://127.0.0.1:{port}"
            log = stack.enter_context((root / f"{label}.log").open("wb"))
            child = subprocess.Popen(
                [sys.executable, ROOT / "scripts/multiprocess_child.py"],
                env={**env, "ECHO_PROCESS_ROLE": label[:-1], "PROBE_LABEL": label, "PROBE_PORT": str(port)},
                cwd=root,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=check.FLAGS,
            )
            stack.callback(terminate, child)
            children[label] = child
            if label.startswith("api"):
                check.wait_for(child, (root / f"ready-{label}").is_file, label)
        for label, child in children.items():
            check.wait_for(child, (root / f"ready-{label}").is_file, label)
        assert len({p.pid for p in children.values()}) == 4
        yield children, addresses
    assert all(p.poll() is not None for p in children.values())


async def wait_until(ready, *, timeout=12):
    async with asyncio.timeout(timeout):
        while not ready():
            await asyncio.sleep(0.03)


async def post(client, key, body=REPORT):
    result = await client.post(BASE, headers={"Idempotency-Key": key}, json=body)
    assert result.status_code == 202, result.status_code
    rid = str(UUID(result.json()["runId"]))
    assert result.headers["location"] == f"{BASE}/{rid}"
    return rid


async def frames(response):
    response.raise_for_status()
    assert response.headers["content-type"].startswith("text/event-stream")
    fields = {}
    async for line in response.aiter_lines():
        if line:
            key, value = line.split(":", 1)
            assert key in {"id", "event", "data"} and key not in fields
            fields[key] = value
        elif fields:
            event = json.loads(fields["data"])
            assert int(fields["id"]) == event["sequence"] and fields["event"] == event["type"]
            yield event
            fields.clear()
    assert not fields, "Truncated SSE frame"


async def replay(client, rid, cursor=0):
    async with client.stream("GET", f"{BASE}/{rid}/events", headers={"Last-Event-ID": str(cursor)}) as reply:
        return [f async for f in frames(reply)]


def verify(sql, rid, events, status="SUCCEEDED"):
    rid = str(UUID(rid))
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert sum(e["type"] == "DONE" for e in events) == 1 and events[-1]["type"] == "DONE"
    end = events[-1]["data"]
    assert end["run_id"] == rid and end["status"] == status, end["status"]
    # The SQL log, not the number or payload of Redis hints, is authoritative.
    persisted = sql(f"SELECT body FROM echo_events_v2 WHERE run_id='{rid}' ORDER BY sequence")
    assert [json.loads(row) for row in persisted.splitlines()] == events
    return dict(events=len(events), done=1, status=status, sql_match=True)


async def late_write(db, lease):
    """Replay the killed worker's stale handle against a new connection and prove rollback."""
    store = Store(db, normalized=True, pooled=True, cohort="leases-v1")
    leases = WorkerLeases(store, enabled=True)
    await store.start(existing=True)
    try:
        async with store.transaction() as tx:
            assert await tx.now_us() >= round(lease.expires_at * 1_000_000)
        try:
            async with store.transaction() as tx:
                await tx.put(lease.owner, "probe", lease.job_id, {"stale": True})
                await leases.assert_fence(tx, lease)
        except AgentError as exc:
            assert (exc.status, exc.code) == (409, "STALE_WORKER_LEASE")
        else:
            raise AssertionError("An expired writer committed")
        assert await store.get(lease.owner, "probe", lease.job_id) is None
    finally:
        await store.close()


class Probe:
    def __init__(self, root, db, sql, broker, children, a, b):
        self.root, self.db, self.sql, self.broker = root, db, sql, broker
        self.children, self.a, self.b = children, a, b

    async def connected(self):
        def ready():
            result = self.broker.command("PUBSUB", "NUMSUB", CHANNEL.decode())
            return result.splitlines() == [CHANNEL.decode(), "4"]

        await wait_until(ready, timeout=20)
        assert all(child.poll() is None for child in self.children.values())

    async def lease(self, rid, kind="run", token=1):
        path = self.root / f"{rid}-{kind}-{token}.json"
        await wait_until(path.is_file)
        result = json.loads(path.read_text(encoding="ascii"))
        lease = Lease(**result["lease"])
        assert lease.kind == kind and lease.job_id == rid and lease.fence_token == token
        return result["worker"], lease

    async def realtime(self, key, *, idempotency=False, outage=False):
        gate = self.root / "hold-run"
        gate.touch()
        if idempotency:
            rid, other = await asyncio.gather(post(self.a, key), post(self.b, key))
            assert rid == other
            conflict = await self.b.post(BASE, headers={"Idempotency-Key": key}, json=QUERY)
            assert conflict.status_code == 409
            assert self.sql("SELECT COUNT(*) FROM echo_runs_v2") == "1"
        else:
            rid = await post(self.a, key)
        worker, _ = await self.lease(rid)
        async with self.b.stream("GET", f"{BASE}/{rid}/events") as response:
            stream = frames(response)
            first = await anext(stream)
            assert first["sequence"] == 1 and first["data"]["stage"] == "queued"

            def hints(n):
                return int((self.root / f"read-{rid}-{n}.json").read_text(encoding="ascii"))

            if outage:
                await asyncio.to_thread(self.broker.stop)
            initial = hints(1)
            start = time.perf_counter()
            gate.unlink()
            second = await anext(stream)
            delay = round((time.perf_counter() - start) * 1000, 3)
            events = [first, second] + [row async for row in stream]
            notified = hints(len(events)) - initial
        result = verify(self.sql, rid, events)
        assert sum(e["type"] == "ARTIFACT_READY" for e in events) == 1
        assert (await self.lease(rid, "feedback"))[0] == worker
        if outage:
            assert self.broker.process is None and notified == 0
            self.broker.start()
            await self.connected()
        else:
            assert notified > 0 and delay < 4_500
        assert await replay(self.a, rid, 1) == events[1:]
        return dict(
            **result,
            worker=worker,
            feedback_lease=True,
            artifact_ready=1,
            release_to_next_ms=delay,
            redis_hints=notified,
            replayed=len(events) - 1,
        )

    async def cancel(self):
        gate = self.root / "hold-feedback"
        gate.touch()
        rid = await post(self.a, "cancel")
        await self.lease(rid, "feedback")
        before = (await self.a.get(f"{BASE}/{rid}")).raise_for_status().json()
        assert before["status"] == "WAITING_OPERATION"
        stopped = (await self.b.post(f"{BASE}/{rid}/cancel")).raise_for_status().json()
        assert stopped["status"] == "CANCELLED"
        gate.unlink()
        rows = await replay(self.a, rid)
        assert [r["type"] for r in rows[-2:]] == ["ABORT", "DONE"]
        assert not any(r["type"] in {"ANSWER", "ARTIFACT_READY"} for r in rows)
        assert not (await self.b.get(f"{BASE}/{rid}/artifacts")).raise_for_status().json()
        return rid, dict(**verify(self.sql, rid, rows, "CANCELLED"), before=before["status"], artifacts=0)

    async def revoke(self):
        gate = self.root / "hold-run"
        gate.touch()
        rid = await post(self.a, "revoke", QUERY)
        await self.lease(rid)
        async with self.b.stream("GET", f"{BASE}/{rid}/events") as response:
            stream = frames(response)
            assert (await anext(stream))["sequence"] == 1
            revoked = self.root / "revoke"
            revoked.touch()
            gate.unlink()
            assert not [row async for row in stream]
        assert (self.root / "denied").exists()
        assert (await self.b.get(f"{BASE}/{rid}")).status_code == 401
        revoked.unlink()
        rows = await replay(self.a, rid)
        return dict(**verify(self.sql, rid, rows), auth_status=401, events_after_revoke=0)

    async def kill(self):
        prefer = self.root / "prefer-one"
        prefer.touch()
        gate = self.root / "hold-run"
        gate.touch()
        rid = await post(self.a, "takeover")
        label, old = await self.lease(rid)
        assert label == "worker1"
        assert (await self.b.get(f"{BASE}/{rid}")).raise_for_status().json()["status"] == "QUEUED"
        terminate(self.children[label])
        start = time.perf_counter()
        gate.unlink()
        prefer.unlink()
        replacement, new = await self.lease(rid, token=old.fence_token + 1)
        delay = round((time.perf_counter() - start) * 1000, 3)
        assert replacement == "worker2" and old.holder_id != new.holder_id
        assert new.expires_at - old.expires_at >= 6
        rows = await replay(self.b, rid)
        assert sum(e["type"] == "ARTIFACT_READY" for e in rows) == 1
        await self.lease(rid, "feedback")
        await late_write(self.db, old)
        return dict(
            **verify(self.sql, rid, rows),
            killed=label,
            replacement=replacement,
            fence_tokens=[old.fence_token, new.fence_token],
            takeover_ms=delay,
            stale_status=409,
            stale_error="STALE_WORKER_LEASE",
            stale_commit=False,
            artifact_ready=1,
        )

    async def run(self):
        await self.connected()
        for client in (self.a, self.b):
            assert (await client.get("/health")).json() == {"status": "ok", "mode": "demo", "model": False}
        results = dict(api=2, workers=2, mode="demo", model=False, subscribers=4)
        results["live"] = await self.realtime("same-key", idempotency=True)
        results["idempotency"] = dict(posts=2, unique_runs=1, conflicting_body=409)
        print("Cross-API admission and live SSE verified", flush=True)
        rid, results["cancel"] = await self.cancel()
        results["revocation"] = await self.revoke()
        print("Cancellation and midstream revocation verified", flush=True)
        results["redis_down"] = await self.realtime("redis-down", outage=True)
        results["redis_restarted"] = await self.realtime("redis-restarted")
        print("Redis outage, SQL fallback and restored subscription verified", flush=True)
        results["takeover"] = await self.kill()
        assert not (await self.a.get(f"{BASE}/{rid}/artifacts")).raise_for_status().json()
        assert self.sql("SELECT COUNT(*) FROM echo_runs_v2") == "6"
        assert self.sql("SELECT SUM(is_done) FROM echo_events_v2") == "6"
        print("Killed lease holder, takeover and stale write rollback verified", flush=True)
        return results


async def exercise(root, db, sql, broker, children, addresses):
    def client(label):
        return httpx.AsyncClient(
            base_url=addresses[label], headers={"Authorization": "Bearer demo"}, timeout=20, trust_env=False
        )

    async with client("api1") as a, client("api2") as b:
        async with asyncio.timeout(90):
            return await Probe(root, db, sql, broker, children, a, b).run()


def cluster(home, redis, root):
    with private_mysql(home, root / "cluster") as (db, sql):
        with SessionRedis(redis, root, check.unused_port()) as broker:
            first = broker.process
            redis_version = next(
                v for v in broker.command("INFO", "server").splitlines() if v.startswith("redis_version:")
            ).split(":")[1]
            mysql_version = sql("SELECT VERSION()")
            with processes(root, db, broker) as (children, addresses):
                result = asyncio.run(exercise(root, db, sql, broker, children, addresses))
            second = broker.process
    assert first is not second and first.poll() is not None and second.poll() is not None
    reaped = sum(child.poll() is not None for child in children.values())
    assert reaped == 4
    return dict(
        **result,
        mysql=mysql_version,
        redis=redis_version,
        api_worker_processes_reaped=reaped,
        redis_processes_reaped=2,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-home", type=Path, required=True)
    parser.add_argument("--redis-server", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--cluster-only", action="store_true")
    group.add_argument("--scale-only", action="store_true")
    args = parser.parse_args()
    if not __debug__ or (not args.redis_server and not args.scale_only) or args.output.exists():
        parser.error("Require assertions, an unused output path and --redis-server unless --scale-only")
    home = args.mysql_home.resolve(strict=True)
    command = "python scripts/multiprocess_check.py --mysql-home <MYSQL_HOME>"
    if not args.scale_only:
        command += " --redis-server <REDIS_SERVER>"
    command += " --output <NEW_JSON>"
    if args.cluster_only or args.scale_only:
        command += " --cluster-only" if args.cluster_only else " --scale-only"
    results = dict(command=command)
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="echo-p9-") as tmp:
        root = Path(tmp)
        if not args.scale_only:
            results["cluster"] = cluster(home, args.redis_server, root)
            results["cluster_seconds"] = round(time.perf_counter() - started, 3)
        if not args.cluster_only:
            before = time.perf_counter()
            results["scale"] = benchmark(home, root)
            results["scale_seconds"] = round(time.perf_counter() - before, 3)
    assert not root.exists()
    results["temporary_directory_removed"] = True
    results["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(results, file, indent=2)
        file.write("\n")


if __name__ == "__main__":
    main()
