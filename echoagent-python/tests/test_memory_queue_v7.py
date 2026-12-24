"""Background learning shares the answer ledger's single writer and consent version."""

import asyncio
from dataclasses import replace

import pytest
from test_memory_races_v7 import NEWER, OLDER, agent, change
from test_memory_v3 import add, run

from echoagent import memory_queue, memory_sources
from echoagent.config import Settings


@pytest.fixture
def config(monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "1")
    return Settings(
        model_url="https://local.invalid", model_token="fake", model_name="test", background_memory=True
    )


async def pause(svc):
    svc.memory_worker.cancel()
    await asyncio.gather(svc.memory_worker, return_exceptions=True)


async def receipt(c, path):
    [job] = (await c.get(path + "/memory-jobs")).raise_for_status().json()
    return job


async def items(c):
    return (await c.get("memories")).raise_for_status().json()["items"]


async def test_newest_declaration_first_and_distinct_fields_survive(config):
    calls = []
    async with agent(calls, config) as (c, svc):
        await pause(svc)
        a, b, d = [await run(c, svc, text) for text in (OLDER, NEWER, "我喜欢简短回答")]
        assert (await receipt(c, a))["state"] == "PENDING" and not await items(c)
        queue = await svc.store.scan("_", "memory_pending")
        assert len(queue) == 3 and OLDER not in str(queue)
        assert await memory_queue.drain(svc.store) == 3
        assert not await memory_queue.drain(svc.store)
        assert (await receipt(c, a))["decision_counts"] == {"STALE": 1}
        for path in (b, d):
            assert (await receipt(c, path))["decision_counts"] == {"ADD": 1}
        assert {e["content"]["text"] for e in await items(c)} == {NEWER, "我喜欢简短回答"}
        assert len(calls) == 3


@pytest.mark.parametrize("enabled", [True, False])
async def test_restart_handles_pending_once_without_repeating_model(tmp_path, config, enabled):
    config = replace(config, database="sqlite+aiosqlite:///" + (tmp_path / "q.db").as_posix())
    calls = []
    async with agent(calls, config) as (c, svc):
        await pause(svc)
        path = await run(c, svc, OLDER)
        original = await receipt(c, path)
        assert original["state"] == "PENDING"
    async with agent(calls, replace(config, background_memory=enabled)) as (c, svc):
        async with asyncio.timeout(5):
            while await svc.store.scan("_", "memory_pending"):
                await asyncio.sleep(0.02)
        job = await receipt(c, path)
        assert job["id"] == original["id"]
        assert job["state"] == ("SUCCEEDED" if enabled else "CANCELLED")
        assert len(await items(c)) == int(enabled)
        assert len(calls) == 1 and not await memory_queue.drain(svc.store)


@pytest.mark.parametrize("action", ["reset", "delete", "edit", "optout", "delete-session", "tamper"])
async def test_pending_job_cannot_recreate_or_change_owner_data(config, action):
    async with agent([], config) as (c, svc):
        await pause(svc)
        if action in ("edit", "delete"):
            mid = await add(c, OLDER)
        path = await run(c, svc, OLDER)
        if action == "reset":
            (await c.post("memories/reset", headers={"Idempotency-Key": "forget"})).raise_for_status()
        elif action == "delete-session":
            sid = (await c.get(path)).json()["sessionId"]
            (await c.delete("sessions/" + sid)).raise_for_status()
        elif action == "optout":
            for version in (0, 1):
                (
                    await c.put(
                        "memory-settings/automatic", json=dict(enabled=bool(version), expectedVersion=version)
                    )
                ).raise_for_status()
        elif action == "tamper":
            owner = (await svc.bridge.principal("demo")).owner
            rid = path.split("/")[-1]
            row = await svc.store.get(owner, "runs", rid)
            row["request"]["message"] = NEWER
            await svc.store.put(owner, "runs", rid, row)
        else:
            await change(c, mid, "update" if action == "edit" else "delete")
        if action in ("delete-session", "reset"):
            assert not await svc.store.scan("_", "memory_pending")
        else:
            await memory_queue.drain(svc.store)
            assert (await receipt(c, path))["state"] == "CANCELLED"
        assert [e["content"]["text"] for e in await items(c)] == ([NEWER] if action == "edit" else [])


async def test_interrupted_write_retries_from_original_job(config, monkeypatch):
    async with agent([], config) as (c, svc):
        await pause(svc)
        path = await run(c, svc, OLDER)
        commit = memory_sources.commit

        async def interrupt(*args):
            await commit(*args)
            raise asyncio.CancelledError

        with monkeypatch.context() as patch:
            patch.setattr(memory_sources, "commit", interrupt)
            with pytest.raises(asyncio.CancelledError):
                await memory_queue.drain(svc.store)
        assert not await items(c)
        assert (await receipt(c, path))["attempts"] == 0
        assert await memory_queue.drain(svc.store) == 1
        assert (await receipt(c, path))["attempts"] == 1 and len(await items(c)) == 1


async def test_only_recognized_auto_preferences_are_queued(config):
    async with agent([], config) as (c, svc):
        await pause(svc)
        await run(c, svc, "我喜欢中文")
        await run(c, svc, "我来自天津大学")
        saved = await run(c, svc, "请记住我的偏好：先举例")
        assert (await receipt(c, saved))["state"] == "SUCCEEDED"
        assert not await svc.store.scan("_", "memory_pending")
