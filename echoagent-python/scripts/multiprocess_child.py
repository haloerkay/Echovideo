"""Local-only R9 fault harness. It never alters endpoints, ledger writes or delivery."""

import asyncio
import json
import os
import runpy
from dataclasses import asdict
from pathlib import Path

import uvicorn

from echoagent.business import Business
from echoagent.contracts import AgentError
from echoagent.service import Service
from echoagent.worker_lease import WorkerLeases


def mark(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="ascii")
    tmp.replace(path)


def launch():
    role = os.environ["ECHO_PROCESS_ROLE"]
    label = os.environ["PROBE_LABEL"]
    if (
        label not in ("api1", "api2", "worker1", "worker2")
        or role != label[:-1]
        or not Path("isolated-demo").is_file()
        or os.environ["ECHO_MODE"] != "demo"
        or "@127.0.0.1:" not in os.environ["ECHO_DATABASE"]
    ):
        raise RuntimeError("Must be run from a disposable demo directory")
    start, page = Service.start, Service.stream_page
    authenticate = Business.principal
    acquire = WorkerLeases.claim

    async def ready(svc):
        await start(svc)
        await asyncio.wait_for(svc.sse.ready.wait(), timeout=15)
        Path(f"ready-{label}").touch()

    async def observe(svc, p, rid, after):
        row = await page(svc, p, rid, after)
        mark(Path(f"read-{rid}-{after + len(row['events'])}.json"), svc.sse.received)
        return row

    async def auth(bridge, token):
        if Path("revoke").exists():
            Path("denied").touch()
            raise AgentError("UNAUTHORIZED", 401)
        return await authenticate(bridge, token)

    async def claim(leases, owner, kind, job_id, holder_id, ttl_s):
        # Let both workers compete normally except when selecting the victim
        # for the deterministic kill. No synthetic claims or release calls.
        if label == "worker2" and kind == "run" and Path("prefer-one").exists():
            return None
        lease = await acquire(leases, owner, kind, job_id, holder_id, ttl_s)
        if lease and kind in {"run", "feedback"}:
            path = Path(f"{job_id}-{kind}-{lease.fence_token}.json")
            mark(path, dict(worker=label, lease=asdict(lease)))
            # Gate after COMMIT, before the first external operation or pulse.
            async with asyncio.timeout(15):
                while Path(f"hold-{kind}").exists():
                    await asyncio.sleep(0.01)
        return lease

    Service.start = ready
    if label == "api2":
        Service.stream_page = observe
        Business.principal = auth
    if role == "worker":
        WorkerLeases.claim = claim
        runpy.run_module("echoagent.worker_runner", run_name="__main__")
    else:
        uvicorn.run(
            "echoagent.app:app",
            host="127.0.0.1",
            port=int(os.environ["PROBE_PORT"]),
            log_level="error",
            access_log=False,
        )


if __name__ == "__main__":
    launch()
