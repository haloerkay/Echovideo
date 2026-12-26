"""R11 timing gates and read observations. Never replace identity, bridge responses or SQL."""

import asyncio
import json
import os
import runpy
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from multiprocess_child import mark

from echoagent.contracts import AgentError
from echoagent.service import Service
from echoagent.worker_grants import Grants
from echoagent.worker_lease import WorkerLeases


def isolated(label, role, env):
    return (
        label in ("worker1", "worker2", "api1", "api2")
        and role == label[:-1]
        and env["ECHO_MODE"] == "business"
        and env["ECHO_ALLOW_PUBLISH"] == "0"
        and all(
            urlsplit(env[name]).hostname == "127.0.0.1"
            for name in ("ECHO_BRIDGE_URL", "ECHO_DATABASE", "ECHO_SSE_REDIS_URL")
        )
    )


async def gate(name):
    async with asyncio.timeout(12):
        while Path(f"hold-{name}").exists():
            await asyncio.sleep(0.01)


def launch():
    label, role = os.environ["PROBE_LABEL"], os.environ["ECHO_PROCESS_ROLE"]
    if not Path("isolated-business").is_file() or not isolated(label, role, os.environ):
        raise RuntimeError("Use the disposable R11 launcher")

    def observe(**data):
        with Path(f"{label}.jsonl").open("a", encoding="ascii") as log:
            log.write(json.dumps(data) + "\n")

    async def request(req):
        name = req.url.path.removeprefix("/api/internal/agent/")
        allowed = {
            "principal",
            "metrics",
            "authorize",
            "authorize-readable",
            "video-context",
            "feedback-snapshot",
        }
        if req.url.host != "127.0.0.1" or name not in allowed:
            observe(blocked=True, publish=name == "creator-publications")
            raise RuntimeError("Unexpected network operation")
        if name == "metrics":
            observe(read=name, day=req.url.params["date"], video=int(req.url.params["videoId"]))
        if name == "feedback-snapshot":
            observe(read=name)

    async def response(resp):
        observe(route=resp.request.url.path.split("/")[-1], http=resp.status_code)

    start, page, deliver = Service.start, Service.stream_page, Service._deliver
    claim, issue, receive = WorkerLeases.claim, Grants.issue, Grants.receive

    async def ready(svc):
        assert svc.bridge.base_url and not svc.allow_publish and not svc.model
        svc.client.event_hooks["request"].append(request)
        svc.client.event_hooks["response"].append(response)
        await start(svc)
        assert svc.grants
        await asyncio.wait_for(svc.sse.ready.wait(), timeout=15)
        Path(f"ready-{label}").touch()

    async def read(svc, p, rid, after):
        row = await page(svc, p, rid, after)
        assert svc.store.normalized and "messages" not in row
        size = len(row["events"])
        assert [evt["sequence"] for evt in row["events"]] == list(range(after + 1, after + size + 1))
        observe(page_size=size, after=after)
        if label == "api2":
            mark(Path(f"read-{rid}-{after + size}.json"), svc.sse.received)
        return row

    async def issue_route(grants, tx, p, kind, job_id, deadline):
        await issue(grants, tx, p, kind, job_id, deadline)
        observe(issued=job_id)

    async def signal_claim(lease):
        path = Path(f"{lease.job_id}-{lease.kind}-{lease.fence_token}.json")
        mark(path, dict(worker=label, lease=asdict(lease)))
        await gate(lease.kind)

    def delayed_signal(lease):
        return label == "worker1" and lease.kind == "run" and Path("kill-after-grant").exists()

    async def accept(grants, lease):
        p = await receive(grants, lease)
        observe(accepted=lease.job_id, fence=lease.fence_token)
        if Path(f"replay-{lease.job_id}").exists():
            try:
                await receive(grants, lease)
            except AgentError as exc:
                assert (exc.code, exc.status) == ("AUTH_CONTEXT_EXPIRED", 401)
                # The first claim and route are still valid. Only the repeated send failed.
                await grants._checked_route(lease)
                observe(replay_denied=lease.job_id)
            else:
                raise AssertionError("Repeated credential exchange succeeded")
        if delayed_signal(lease):
            # The R9 controller only sees the claim once this worker has actually
            # consumed its grant. Kill before work so a fresh fence may safely resume.
            await signal_claim(lease)
        if Path("hold-grant").exists():
            Path(f"granted-{lease.job_id}").touch()
            await gate("grant")
        return p

    async def acquire(leases, owner, kind, job_id, holder_id, ttl_s):
        if label == "worker2" and kind == "run" and Path("prefer-one").exists():
            return None
        lease = await claim(leases, owner, kind, job_id, holder_id, ttl_s)
        if lease and kind in {"run", "feedback"} and not delayed_signal(lease):
            await signal_claim(lease)
        return lease

    async def before_delivery(svc, p, rid, out, counter):
        if out.meta.get("feedbackRunId") == rid and Path("hold-delivery").exists():
            Path(f"staged-{rid}").touch()
            await gate("delivery")
        return await deliver(svc, p, rid, out, counter)

    Service.start = ready
    Service.stream_page = read
    if role == "worker":
        Service._deliver = before_delivery
        WorkerLeases.claim = acquire
        Grants.receive = accept
        runpy.run_module("echoagent.worker_runner", run_name="__main__")
    else:
        Grants.issue = issue_route
        uvicorn.run(
            "echoagent.app:app",
            host="127.0.0.1",
            port=int(os.environ["PROBE_PORT"]),
            log_level="error",
            access_log=False,
        )


if __name__ == "__main__":
    launch()
