"""Exactly one credential transfer per authorized lease, including races and failures."""

import asyncio

import pytest
from test_worker_grants_v9 import certificates, denied, pair, prepare  # noqa: F401

from echoagent.contracts import AgentError


@pytest.mark.parametrize("kind", ["run", "index"])
async def test_concurrent_redemption_and_takeover(pair, kind):  # noqa: F811
    lease, _ = await prepare(pair, kind)
    replies = await asyncio.gather(*(pair.worker.receive(lease) for _ in range(3)), return_exceptions=True)
    assert replies.count(pair.p) == 1 and pair.calls == 1
    assert (
        sum(
            isinstance(r, AgentError) and r.status == 401 and r.code == "AUTH_CONTEXT_EXPIRED"
            for r in replies
        )
        == 2
    )
    renewed = await pair.leases.renew(lease, 15)
    with denied():
        await pair.worker.receive(renewed)
    await pair.leases.release(renewed)
    successor = await pair.leases.claim(lease.owner, kind, lease.job_id, "next", 15)
    assert successor.fence_token > lease.fence_token
    assert await pair.worker.receive(successor) == pair.p
    with denied():
        await pair.worker.receive(successor)
    assert pair.calls == 2


async def test_failed_website_revalidation_does_not_reopen_transfer(pair):  # noqa: F811
    lease, _ = await prepare(pair)
    pair.status = 401
    with denied():
        await pair.worker.receive(lease)
    pair.status = 200
    with denied():
        await pair.worker.receive(lease)
    assert pair.calls == 1
