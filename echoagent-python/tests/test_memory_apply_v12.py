"""Two explicit owner actions, one versioned transaction and no background edits."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from test_memory_races_v7 import NEWER, OLDER, agent, change
from test_memory_v3 import add, run

from echoagent import memory_consolidation as reviews
from echoagent import memory_sources, memory_vectors
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.store import Tx


@pytest.fixture(autouse=True)
def memory_on(monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "0")


async def proposal(c, svc, text=OLDER):
    p = await svc.bridge.principal("demo")
    await run(c, svc, "请记住我的偏好：" + OLDER)
    manual = await add(c, text)
    [review] = await reviews.generate(svc, p)
    keep, retire = review["items"]
    assert keep["origin"] == "MANUAL" and keep["id"] == manual
    assert retire["origin"] == "EXPLICIT"
    return p, review, {ref["id"]: ref["version"] for ref in review["items"]}


@pytest.mark.parametrize("normalized", [False, True])
@pytest.mark.parametrize(
    ("value", "action"), [(OLDER, "DUPLICATE"), ("我喜欢用汉语回答", "MERGE"), (NEWER, "CONFLICT")]
)
async def test_separate_confirmation_and_atomic_application(normalized, value, action):
    async with agent([], Settings(memory_consolidation=True, storage_normalized=normalized)) as (c, svc):
        p, item, versions = await proposal(c, svc, value)
        assert item["action"] == action
        keep, target = versions
        before = await svc.store.scan(p.owner, "memory")
        await svc.store.put(p.owner, memory_vectors.CURRENT, target, "slot")
        await svc.store.put(p.owner, memory_vectors.CACHE, "slot", {"old": True})
        args = svc, p, item["id"], versions
        with pytest.raises(AgentError, match="MEMORY_VERSION_CONFLICT"):
            await reviews.apply_confirmed(*args)
        await reviews.review(svc, p, item["id"], "CONFIRM")
        assert before == await svc.store.scan(p.owner, "memory")
        with pytest.raises(AgentError, match="INVALID_REQUEST"):
            await reviews.apply_confirmed(*args, discard=keep)
        if action == "CONFLICT":
            with pytest.raises(AgentError, match="INVALID_REQUEST"):
                await reviews.apply_confirmed(*args)
        options = {"discard": target} if action == "CONFLICT" else {}
        receipts = await asyncio.gather(*(reviews.apply_confirmed(*args, **options) for _ in range(3)))
        assert receipts[0] == receipts[1] == receipts[2]
        assert receipts[0]["action"] == "DELETED" and receipts[0]["id"] == target
        assert await svc.store.scan(p.owner, "memory") == {keep: before[keep]}
        assert (await c.get("memory-settings")).json()["eraseEpoch"] == 1
        for ns in (memory_vectors.CURRENT, memory_vectors.CACHE, memory_sources.ORIGINS, reviews.REVIEWS):
            assert not await svc.store.scan(p.owner, ns)


@pytest.mark.parametrize(
    "case",
    [
        "edit",
        "delete",
        "source",
        "version",
        "extra",
        "missing",
        "reject",
        "manual",
        "disabled",
        "other",
        "token",
        "off",
        "boolean",
    ],
)
async def test_confirmation_is_not_an_authorization_or_version_bypass(case):
    async with agent([], Settings(memory_consolidation=True)) as (c, svc):
        p, item, versions = await proposal(c, svc)
        other = await svc.bridge.principal("other")
        principal = p
        expected = 409
        keep, target = versions
        if case == "manual":
            await change(c, target, "update")
            [item] = await reviews.generate(svc, p)
            versions = {v["id"]: v["version"] for v in item["items"]}
        await reviews.review(svc, p, item["id"], "REJECT" if case == "reject" else "CONFIRM")
        if case in ("edit", "delete"):
            await change(c, keep, "update" if case == "edit" else "delete")
        elif case == "source":
            origin = await svc.store.get(p.owner, memory_sources.ORIGINS, target)
            origin["observed"] = datetime.now(UTC).isoformat()
            await svc.store.put(p.owner, memory_sources.ORIGINS, target, origin)
        elif case == "version":
            versions[keep] += 1
        elif case == "boolean":
            versions[keep] = True
            expected = 400
        elif case == "extra":
            versions["0" * 36] = 1
            expected = 400
        elif case == "missing":
            del versions[keep]
        elif case == "disabled":
            svc.settings = replace(svc.settings, memory_consolidation=False)
            expected = 404
        elif case == "other":
            principal = other
            expected = 404
        elif case == "token":
            principal = replace(p, token=other.token)
            expected = 403
        elif case == "off":
            (await c.patch("memory-settings", json=dict(expectedVersion=0, mode="OFF"))).raise_for_status()
            expected = 400
        before = await svc.store.scan(p.owner, "memory")
        with pytest.raises(AgentError) as failure:
            await reviews.apply_confirmed(svc, principal, item["id"], versions)
        assert failure.value.status == expected
        assert await svc.store.scan(p.owner, "memory") == before


async def test_expiring_preference_cannot_implicitly_replace_a_permanent_one():
    async with agent([], Settings(memory_consolidation=True)) as (c, svc):
        p, _, versions = await proposal(c, svc)
        keep, target = versions
        manual = await svc.store.get(p.owner, "memory", keep)
        manual["content"]["expiresAt"] = (datetime.now(UTC) + timedelta(days=5)).isoformat()
        await svc.store.put(p.owner, "memory", keep, manual)
        [item] = await reviews.generate(svc, p)
        await reviews.review(svc, p, item["id"], "CONFIRM")
        args = svc, p, item["id"], versions
        with pytest.raises(AgentError, match="INVALID_REQUEST"):
            await reviews.apply_confirmed(*args)
        assert (await reviews.apply_confirmed(*args, discard=target))["action"] == "DELETED"
        assert await svc.store.get(p.owner, "memory", keep) == manual


async def test_stale_auto_entry_must_be_named(monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "1")
    settings = Settings(
        memory_consolidation=True,
        model_url="https://model.invalid",
        model_name="local",
        model_token="fixture",
    )
    async with agent([], settings) as (c, svc):
        p = await svc.bridge.principal("demo")
        await run(c, svc, OLDER)
        [(mid, origin)] = (await svc.store.scan(p.owner, memory_sources.ORIGINS)).items()
        origin["observed"] = (datetime.now(UTC) - timedelta(days=181)).isoformat()
        await svc.store.put(p.owner, memory_sources.ORIGINS, mid, origin)
        [item] = await reviews.generate(svc, p)
        assert item["action"] == "STALE"
        await reviews.review(svc, p, item["id"], "CONFIRM")
        with pytest.raises(AgentError, match="INVALID_REQUEST"):
            await reviews.apply_confirmed(svc, p, item["id"], {mid: 1})
        result = await reviews.apply_confirmed(svc, p, item["id"], {mid: 1}, discard=mid)
        assert result["action"] == "DELETED" and not await svc.store.scan(p.owner, "memory")


async def test_mid_write_crash_rolls_back_then_replays_after_restart(monkeypatch, tmp_path):
    settings = Settings(
        memory_consolidation=True, database="sqlite+aiosqlite:///" + (tmp_path / "apply.db").as_posix()
    )
    async with agent([], settings) as (c, svc):
        p, item, versions = await proposal(c, svc)
        confirmed = await reviews.review(svc, p, item["id"], "CONFIRM")
        before = await svc.store.scan(p.owner, "memory")
        put = Tx.put

        async def interrupted(tx, owner, ns, key, value):
            await put(tx, owner, ns, key, value)
            if ns == "memory_keys":
                raise RuntimeError("simulated crash")

        with monkeypatch.context() as patch:
            patch.setattr(Tx, "put", interrupted)
            with pytest.raises(RuntimeError):
                await reviews.apply_confirmed(svc, p, item["id"], versions)
        assert await svc.store.scan(p.owner, "memory") == before
        assert await reviews.list_reviews(svc, p) == [confirmed]
    async with agent([], settings) as (_, svc):
        result = await reviews.apply_confirmed(svc, p, item["id"], versions)
    async with agent([], settings) as (_, svc):
        assert result == await reviews.apply_confirmed(svc, p, item["id"], versions)
        assert len(await svc.store.scan(p.owner, "memory")) == 1
