"""No remote provider. Cross-session review is a local, revocable suggestion only."""

import asyncio
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
import test_storage_pooled_v9
from sqlalchemy import insert
from test_memory_queue_v7 import pause
from test_memory_races_v7 import OLDER, agent
from test_memory_v3 import add, run

from echoagent import memory_consolidation as reviews
from echoagent import memory_maintenance as jobs
from echoagent import memory_queue
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.ledger import fingerprint, stamp
from echoagent.store import docs

private_database = test_storage_pooled_v9.private_database


if os.getenv("ECHO_TEST_STORAGE_MYSQL_HOME"):

    async def test_owner_fenced_review_across_mysql_pools(monkeypatch, private_database):
        monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
        monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "1")
        settings = Settings(
            memory_consolidation=True,
            background_memory=True,
            storage_normalized=True,
            worker_leases=True,
            storage_pooled=True,
            database=private_database,
        )
        async with agent([], settings) as (c, left), agent([], settings) as (_, right):
            await pause(right)
            p = await seed(c, left)
            assert (
                sum(
                    await asyncio.gather(
                        jobs.maintain(left.store, left.leases), jobs.maintain(right.store, right.leases)
                    )
                )
                == 1
            )
            [review] = await reviews.list_reviews(right, p)
            assert review["action"] == "DUPLICATE"
            assert [i["origin"] for i in review["items"]] == ["MANUAL", "EXPLICIT"]
            assert await reviews.list_reviews(left, p) == [review]
            assert not await left.store.due("_", jobs.QUEUE)
            for n in range(5):
                await add(c, f"跨进程偏好 {n}")
            assert await right.store.scan("_", jobs.QUEUE)
            assert not await right.store.due("_", jobs.QUEUE)
            (await c.post("memories/reset", headers={"Idempotency-Key": "reset"})).raise_for_status()
            assert not await right.store.scan("_", jobs.QUEUE)
            assert not await reviews.list_reviews(right, p)


@pytest.fixture(params=[False, True], ids=["document", "indexed"])
def config(request, monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "1")
    return Settings(
        memory_consolidation=True,
        background_memory=True,
        storage_normalized=request.param,
        worker_leases=True,
    )


async def seed(c, svc, token="demo"):
    await pause(svc)
    p = await svc.bridge.principal(token)
    await run(c, svc, "请记住我的偏好：" + OLDER)
    await add(c, OLDER)
    for n in range(2):
        await add(c, f"记录分类 {n}")
    assert not await svc.store.get("_", jobs.QUEUE, fingerprint(p.owner))
    await add(c, "另一种分类")
    return p


async def test_old_manual_anchor_survives_page_boundary(config):
    async with agent([], config) as (c, svc):
        await pause(svc)
        p = await svc.bridge.principal("demo")
        # One relationship between the first and the last UUID on different pages.
        async with svc.store.transaction() as tx:
            await tx.guard_owner(p.owner)
            rows = []
            for n in range(1, 132):
                mid = str(UUID(int=n))
                content = dict(
                    kind="PREFERENCE",
                    text=OLDER if n in (1, 131) else f"创作目标 {n}",
                    scope=dict(type="USER", key="self"),
                    expiresAt=None,
                )
                item = dict(id=mid, version=1, sequence=n, createdAt=stamp(), content=content)
                rows.append(dict(owner=p.owner, namespace="memory", name=mid, body=item))
            await tx.execute(insert(docs), rows)
            from echoagent.memory import settings

            conf = await settings(tx, p.owner)
            await tx.put(p.owner, "prefs", "memory", {**conf, "sequence": 131})
        await add(c, OLDER, "VIDEO", "1001")
        await add(c, OLDER, "VIDEO", "1001")
        [proposal] = await reviews.generate(svc, p)
        assert {r["id"] for r in proposal["items"]} == {rows[0]["name"], rows[-1]["name"]}
        await reviews.review(svc, p, proposal["id"], "REJECT")
        [retry] = await reviews.generate(svc, p)
        assert retry == {**proposal, "status": "REJECTED"}
        assert await reviews.generate(svc, await svc.bridge.principal("other")) == []


async def test_cross_session_review_keeps_owner_edits_and_rechecks_deletion(config):
    async with agent([], config) as (c, svc):
        await pause(svc)
        p = await svc.bridge.principal("demo")
        sessions = []
        for text in (OLDER, "我喜欢简短回答"):
            path = await run(c, svc, "请记住我的偏好：" + text)
            sessions.append((await c.get(path)).raise_for_status().json()["sessionId"])
            await add(c, text)
        assert sessions[0] != sessions[1]
        await add(c, "其他内容")
        before = await svc.store.scan(p.owner, "memory")
        assert await jobs.maintain(svc.store, svc.leases) == 1
        generated = await reviews.list_reviews(svc, p)
        assert len(generated) == 2
        assert all([r["origin"] for r in i["items"]] == ["MANUAL", "EXPLICIT"] for i in generated)
        assert before == await svc.store.scan(p.owner, "memory")
        target = next(i for i in generated if before[i["items"][0]["id"]]["content"]["text"] == OLDER)
        await reviews.review(svc, p, target["id"], "CONFIRM")
        (await c.delete("sessions/" + sessions[0])).raise_for_status()
        with pytest.raises(AgentError, match="MEMORY_VERSION_CONFLICT"):
            await reviews.apply_confirmed(svc, p, target["id"], {r["id"]: 1 for r in target["items"]})
        assert await svc.store.get(p.owner, "memory", target["items"][0]["id"])
        assert len(await reviews.list_reviews(svc, p)) == 1


async def test_durable_no_text_review_survives_restart_and_claim_contention(config, tmp_path):
    cfg = replace(config, database="sqlite+aiosqlite:///" + (tmp_path / "queue.db").as_posix())
    async with agent([], cfg) as (c, svc):
        p = await seed(c, svc)
        [marker] = (await svc.store.scan("_", jobs.QUEUE)).values()
        assert set(marker) == {"owner", "epochs", "sequence", "after"} and OLDER not in str(marker)
        assert marker["sequence"] == 5
        lease = await svc.leases.claim(p.owner, "memory", "review", "other-worker", 60)
        assert not await jobs.maintain(svc.store, svc.leases)
        await svc.leases.release(lease)
        assert not await reviews.list_reviews(svc, p)
    async with agent([], cfg) as (_, svc):
        async with asyncio.timeout(6):
            while await svc.store.scan("_", jobs.QUEUE):
                await asyncio.sleep(0.02)
        [proposal] = await reviews.list_reviews(svc, p)
        assert proposal["status"] == "PENDING_REVIEW"
        assert not await jobs.maintain(svc.store, svc.leases)


async def test_cooldown_marker_coalesces_and_does_not_override_review(config):
    async with agent([], config) as (c, svc):
        p = await seed(c, svc)
        assert await jobs.maintain(svc.store, svc.leases) == 1
        [proposal] = await reviews.list_reviews(svc, p)
        await reviews.review(svc, p, proposal["id"], "REJECT")
        for n in range(4):
            await add(c, f"想学剪辑 {n}")
        assert not await svc.store.scan("_", jobs.QUEUE)
        await add(c, "想学后期")
        await add(c, "想学后期")
        [marker] = (await svc.store.scan("_", jobs.QUEUE)).values()
        assert marker["sequence"] == 11
        assert datetime.fromisoformat(marker["after"]) > datetime.now(UTC) + timedelta(hours=23)
        assert not await jobs.maintain(svc.store, svc.leases)
        state = await svc.store.get(p.owner, jobs.STATE, "review")
        state["completed"] = (datetime.now(UTC) - timedelta(days=2)).isoformat()
        async with svc.store.transaction() as tx:
            await tx.put(p.owner, jobs.STATE, "review", state)
            await jobs.schedule(tx, p.owner, await tx.get(p.owner, "prefs", "memory"))
        assert sum(await asyncio.gather(*(jobs.maintain(svc.store, svc.leases) for _ in range(2)))) == 1
        assert sorted(i["status"] for i in await reviews.list_reviews(svc, p)) == [
            "PENDING_REVIEW",
            "REJECTED",
        ]


@pytest.mark.parametrize("event", ["reset", "optout", "off", "readonly", "erase", "mismatch"])
async def test_pending_maintenance_is_not_authority(config, event):
    async with agent([], config) as (c, svc):
        p = await seed(c, svc)
        if event == "reset":
            (await c.post("memories/reset", headers={"Idempotency-Key": "reset"})).raise_for_status()
        elif event == "optout":
            (
                await c.put("memory-settings/automatic", json={"expectedVersion": 0, "enabled": False})
            ).raise_for_status()
        elif event in {"off", "readonly"}:
            (
                await c.patch(
                    "memory-settings",
                    json={"mode": "OFF" if event == "off" else "READ_ONLY", "expectedVersion": 0},
                )
            ).raise_for_status()
        elif event == "erase":
            mid = next(iter(await svc.store.scan(p.owner, "memory")))
            (
                await c.delete(
                    "memories/" + mid, params={"expectedVersion": 1}, headers={"Idempotency-Key": "erase"}
                )
            ).raise_for_status()
        else:
            key = fingerprint(p.owner)
            marker = await svc.store.get("_", jobs.QUEUE, key)
            await svc.store.put("_", jobs.QUEUE, key, {**marker, "sequence": 7})
        assert not await jobs.maintain(svc.store, svc.leases)
        assert not await svc.store.scan(p.owner, reviews.REVIEWS)
        if event != "mismatch":
            assert not await svc.store.scan("_", jobs.QUEUE)


async def test_failed_commit_does_not_lose_marker(config, monkeypatch):
    async with agent([], config) as (c, svc):
        p = await seed(c, svc)
        original = reviews._active

        async def interrupt(*args, **kw):
            await original(*args, **kw)
            raise RuntimeError("interrupted")

        with monkeypatch.context() as guard:
            guard.setattr(reviews, "_active", interrupt)
            with pytest.raises(RuntimeError, match="interrupted"):
                await jobs.maintain(svc.store, svc.leases)
        assert not await reviews.list_reviews(svc, p)
        assert await jobs.maintain(svc.store, svc.leases) == 1
        assert len(await reviews.list_reviews(svc, p)) == 1


@pytest.mark.parametrize("off", ["manual", "auto", "background"])
async def test_switches_do_not_imply_consent(config, monkeypatch, off):
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "0" if off == "auto" else "1")
    cfg = replace(config, background_memory=off != "background", memory_consolidation=off != "manual")
    async with agent([], cfg) as (c, svc):
        for _ in range(5):
            await add(c, OLDER)
        assert not await svc.store.scan("_", jobs.QUEUE)
        assert not await svc.store.scan((await svc.bridge.principal("demo")).owner, jobs.STATE)


async def test_extraction_schedules_and_review_calls_no_provider(config):
    calls = []
    async with agent(
        calls, replace(config, model_url="https://local.invalid", model_name="test", model_token="fake")
    ) as (c, svc):
        await pause(svc)
        p = await svc.bridge.principal("demo")
        for text in (OLDER, OLDER, "创作习惯一", "创作习惯二"):
            await add(c, text)
        await run(c, svc, "我喜欢简短回答")
        assert await memory_queue.drain(svc.store, leases=svc.leases, consolidate=True) == 1
        assert await jobs.maintain(svc.store, svc.leases) == 1
        assert len(calls) == 1
        assert len(await reviews.list_reviews(svc, p)) == 1


@pytest.mark.parametrize("mixed_writers", [False, True])
async def test_global_sequence_advances_without_comparing_scoped_bodies(config, mixed_writers):
    async with agent([], config) as (c, svc):
        p = await seed(c, svc)
        if mixed_writers:
            svc.settings = replace(config, memory_consolidation=False)
        await add(c, OLDER, "VIDEO", "1001")
        if mixed_writers:
            svc.settings = config
            assert not await jobs.maintain(svc.store, svc.leases)
        [marker] = (await svc.store.scan("_", jobs.QUEUE)).values()
        assert marker["sequence"] == 6
        assert await jobs.maintain(svc.store, svc.leases) == 1
        [proposal] = await reviews.list_reviews(svc, p)
        assert proposal["action"] == "DUPLICATE"


async def test_bad_account_cannot_block_a_later_account(config, monkeypatch):
    async with agent([], config) as (c, svc):
        await seed(c, svc)
        c.headers["authorization"] = "Bearer other"
        await seed(c, svc, "other")
        [bad, good] = (await svc.store.due("_", jobs.QUEUE)).values()
        original = reviews._active

        async def fail_one(tx, owner, *, generate=False):
            result = await original(tx, owner, generate=generate)
            if owner == bad["owner"]:
                raise AgentError("STORAGE_CORRUPT", 503)
            return result

        with monkeypatch.context() as guard:
            guard.setattr(reviews, "_active", fail_one)
            with pytest.raises(AgentError, match="STORAGE_CORRUPT"):
                await jobs.maintain(svc.store, svc.leases)
        assert not await svc.store.scan(bad["owner"], reviews.REVIEWS)
        assert len(await svc.store.scan(good["owner"], reviews.REVIEWS)) == 1
        assert list((await svc.store.scan("_", jobs.QUEUE)).values()) == [bad]
        assert await jobs.maintain(svc.store, svc.leases) == 1
