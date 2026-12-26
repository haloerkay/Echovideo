"""Check the live rollout's offline cutover gates independently of local daemons."""

import asyncio
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from echoagent import rollout
from echoagent.contracts import AgentError


@pytest.fixture
def live(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import rollout_live_check

    return rollout_live_check


@pytest.fixture
def sample(live):
    rid, sid, trace = str(uuid4()), str(uuid4()), uuid4().hex
    refs = ["runs/" + rid, "sessions/" + sid, "traces/" + trace]
    run = live.Run("receipt", {"message": "example"}, refs, {}, [{}, {}])
    return run, [rid, sid, trace, run.key, "SUCCEEDED", "2", "1", "2", "1", "2"]


@pytest.fixture
def config(tmp_path):
    return rollout.Config(
        f"sqlite+aiosqlite:///{tmp_path}/rollout.db",
        "http://127.0.0.1:8801/api",
        "http://127.0.0.1:8802",
        "http://127.0.0.1:8803",
    )


@pytest.mark.parametrize(
    ("column", "bad"),
    [
        (0, "other-run"),
        (1, "other-session"),
        (2, "other-trace"),
        (3, "other-key"),
        (4, "RUNNING"),
        (4, "WAITING_OPERATION"),
        (4, "QUEUED"),
        (4, "UNKNOWN"),
        (4, "FAILED"),
        (5, "1"),
        (5, "3"),
        (6, "2"),
        (7, "3"),
        (8, "0"),
        (8, "2"),
        (9, "1"),
        (9, "NULL"),
    ],
)
def test_ledger_discrepancy_halts_transfer(live, sample, column, bad):
    run, row = sample
    assert live.audit([row], [run]) == dict(runs=1, frames=2, unique_done=1)
    row[column] = bad
    with pytest.raises(ValueError):
        live.audit([row], [run])


@pytest.mark.parametrize(("actual", "expected"), [(0, 1), (1, 0), (1, 2), (2, 1), (2, 2)])
def test_gaps_and_duplicates_are_never_reconciled(live, sample, actual, expected):
    run, row = sample
    with pytest.raises(ValueError):
        live.audit([row] * actual, [run] * expected)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("active", 1),
        ("uncertain", 1),
        ("verified", False),
        ("mutations", 0),
        ("epoch", 2),
        ("source", "python"),
        ("target", "java"),
        ("account", "foreign"),
    ],
)
def test_blind_rollback_keeps_writer_frozen(live, config, sample, key, value):
    actor = rollout.account("tenant", "43")
    run, _ = sample

    async def accept():
        routes = rollout.Routes(config)
        try:
            await routes.open()
            writer, _ = await routes.select(actor, [], "accepted", run.key)
            await routes.record(actor, writer, run.resources, "accepted")
        finally:
            await routes.store.close()

    asyncio.run(accept())
    pin = live.manage(config, actor, "freeze")
    assert pin == dict(writer="java", epoch=1, mutations=1, frozen=True)
    data = live.manifest(pin, actor, [run], verified=True)
    live.refuse(config, actor, dict(data, **{key: value}))
    assert live.manage(config, actor, "show") == pin


def test_reconcile_each_run_before_transferring_one_account(live, sample, config, monkeypatch):
    owner, other = rollout.account("tenant", "43"), rollout.account("tenant", "88")
    source = SimpleNamespace(config=config, b=SimpleNamespace(who=owner))
    run, row = sample
    pin = live.manage(config, owner, "freeze")
    monkeypatch.setattr(live, "ledger", lambda *args: [])
    with pytest.raises(ValueError):
        live.promote(source, pin, [run])
    assert live.manage(config, owner, "show") == pin
    monkeypatch.setattr(live, "ledger", lambda *args: [row])
    result = live.promote(source, pin, [run])
    assert result["epoch"] == 2 and result["target"] == "python" and result["verified"]
    assert live.manage(config, other, "show") == rollout.initial()

    async def verify():
        routes = rollout.Routes(config)
        try:
            await routes.open()
            assert await routes.select(owner, run.resources, None, None) == ("java", live.HISTORY)
            with pytest.raises(AgentError, match=live.BOUND):
                await routes.select(owner, [], "retry", run.key)
            with pytest.raises(AgentError, match=live.HISTORY):
                await routes.select(owner, run.resources[1:2], "old-session", None)
            with pytest.raises(AgentError, match=live.HISTORY):
                await routes.select(owner, run.resources[1:2], "old-session-and-key", run.key)
            # Both rejections precede dispatch. No unresolved attempt or
            # mutation count should follow the owner into the next epoch.
            assert (await routes.manage(owner, "show")) == dict(
                writer="python", epoch=2, mutations=0, frozen=False
            )
            assert await routes.select(other, [], "owner-local", run.key) == ("java", None)
        finally:
            await routes.store.close()

    asyncio.run(verify())


def test_unresolved_ack_cannot_travel_to_new_writer(live, config, sample):
    actor = rollout.account("t", "1")
    run, _ = sample

    async def lost():
        routes = rollout.Routes(config)
        try:
            await routes.open()
            await routes.select(actor, [], "missing-ack", run.key)
        finally:
            await routes.store.close()

    asyncio.run(lost())
    pin = live.manage(config, actor, "freeze")
    live.refuse(config, actor, live.manifest(pin, actor, [run], verified=True))
    assert list(live.manage(config, actor, "show")["pending"]) == ["missing-ack"]


@pytest.mark.parametrize(
    ("method", "name", "side"),
    [
        ("POST", "creator-publications", "python"),
        ("POST", "creator-publications", "java"),
        ("DELETE", "metrics", "java"),
        ("GET", "metrics", "unknown"),
        ("POST", "login", "python"),
    ],
)
def test_site_observation_boundary_is_read_only(live, method, name, side):
    from rollout_live_setup import observer

    calls = Counter()
    fake = SimpleNamespace(owner={"Authorization": "Bearer sample"}, other={"Authorization": "Bearer other"})
    with TestClient(observer("http://127.0.0.1:1", fake, calls)) as c:
        result = c.request(method, f"/{side}/api/internal/agent/{name}", headers=fake.owner)
    assert result.status_code == 403
    assert calls == {"publish" if name == "creator-publications" else "unexpected": 1}


async def test_delay_hook_never_substitutes_a_delivery_result(live):
    sent = []

    async def deliver(_, rid, *args):
        sent.append(rid)
        return rid

    svc = SimpleNamespace(_deliver=deliver)
    with live.staged(svc) as (wait, release):
        pending = asyncio.create_task(
            svc._deliver(None, "x", SimpleNamespace(meta={"feedbackRunId": "x"}), None)
        )
        await asyncio.to_thread(wait, "x")
        assert not pending.done()
        assert await svc._deliver(None, "n", SimpleNamespace(meta={}), None) == "n"
        release()
        assert await pending == "x"
    assert svc._deliver is deliver and sent == ["n", "x"]
