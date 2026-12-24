"""Move real memory API writes into the gaps before delivery, recovery and video authorization."""

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest
from test_checkpoints_v6 import interrupt, settings, settled
from test_memory_v3 import add, run
from test_memory_v3 import fixture as preferences

from echoagent.app import build_app
from echoagent.config import Settings

OLDER = "我喜欢用中文回答"
NEWER = "我喜欢用英文回答"


@pytest.fixture(autouse=True)
def isolate_memory(monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "0")


@asynccontextmanager
async def agent(calls, conf):
    def provider(request):
        calls.append(json.loads(request.content)["messages"])
        message = {"role": "assistant", "content": "收到你的想法了。"}
        return httpx.Response(200, json={"choices": [{"message": message}], "usage": {"total_tokens": 37}})

    app = build_app(conf, httpx.MockTransport(provider))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://local/api/agent/",
            headers={"authorization": "Bearer demo"},
            transport=httpx.ASGITransport(app=app),
        ) as client,
    ):
        yield client, app.state.service


async def change(client, mid, action, video=False):
    url = f"memories/{mid}"
    headers = {"Idempotency-Key": "edit-once"}
    if action == "delete":
        result = await client.delete(url, params={"expectedVersion": 1}, headers=headers)
    else:
        scope = dict(type="VIDEO", key="1001") if video else dict(type="USER", key="self")
        body = dict(expectedVersion=1, content=dict(kind="PREFERENCE", text=NEWER, scope=scope))
        result = await client.patch(url, json=body, headers=headers)
    result.raise_for_status()


def assert_blocked(row):
    snap = row["snapshot"]
    assert snap["status"] == "FAILED" and snap["errorCode"] == "MEMORY_CONTEXT_CHANGED"
    assert snap["answer"] is None
    assert not {"ANSWER", "TEXT_DELTA"} & {event["type"] for event in row["events"]}
    assert [event["type"] for event in row["events"]].count("DONE") == 1


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("action", ["update", "delete"])
async def test_pending_extraction_cannot_restore_a_preference_changed_by_its_owner(
    monkeypatch, explicit, action
):
    # Sharing is disabled. There are no model references to catch a stale write.
    calls = []
    conf = Settings(model_url="https://local.invalid", model_token="fake", model_name="offline")
    async with agent(calls, conf) as (client, svc):
        if not explicit:
            response = await client.put(
                "memory-settings/automatic", json=dict(enabled=True, expectedVersion=0)
            )
            response.raise_for_status()
        mid = await add(client, OLDER)
        deliver = svc.ledger.deliver

        async def edit_first(*args):
            await change(client, mid, action)
            return await deliver(*args)

        monkeypatch.setattr(svc.ledger, "deliver", edit_first)
        path = await run(client, svc, "请记住" + OLDER if explicit else OLDER)
        assert len(calls) == int(not explicit)
        items = (await client.get("memories")).raise_for_status().json()["items"]
        expected = [(mid, 2, NEWER)] if action == "update" else []
        assert [(e["id"], e["version"], e["content"]["text"]) for e in items] == expected
        jobs = (await client.get(path + "/memory-jobs")).raise_for_status().json()
        assert not any(job.get("decision_counts", {}).get("ADD") for job in jobs)
        p = await svc.bridge.principal("demo")
        row = await settled(svc, p, path.split("/")[-1])
        if explicit:
            assert_blocked(row)
        else:
            assert row["snapshot"]["status"] == "SUCCEEDED"


@pytest.mark.parametrize("oversized", [False, True])
async def test_overview_with_no_rendered_items_is_revalidated_before_delivery(monkeypatch, oversized):
    async with preferences() as (client, svc, calls, _, release):
        release.set()
        if oversized:
            # Escaping a valid 1024-byte preference takes the whole page.
            await add(client, "<" * 1024)
        deliver = svc.ledger.deliver

        async def add_first(*args):
            await add(client, NEWER)
            return await deliver(*args)

        monkeypatch.setattr(svc.ledger, "deliver", add_first)
        path = await run(client, svc, "查看我的记忆")
        p = await svc.bridge.principal("demo")
        assert_blocked(await settled(svc, p, path.split("/")[-1]))
        assert not calls
        monkeypatch.setattr(svc.ledger, "deliver", deliver)
        fresh = await run(client, svc, "查看我的记忆")
        assert NEWER in (await client.get(fresh)).json()["answer"]["text"]


@pytest.mark.parametrize(("action", "status"), [("update", 409), ("delete", 404)])
async def test_video_item_read_cannot_return_old_text_after_slow_authorization(monkeypatch, action, status):
    async with preferences() as (client, svc, *_):
        mid = await add(client, OLDER, "VIDEO", "1001")
        require = svc.bridge.require
        started, release = asyncio.Event(), asyncio.Event()

        async def wait_for_edit(*args, **kwargs):
            if not started.is_set():
                started.set()
                await release.wait()
            return await require(*args, **kwargs)

        monkeypatch.setattr(svc.bridge, "require", wait_for_edit)
        async with asyncio.timeout(10):
            pending = asyncio.create_task(client.get(f"memories/{mid}"))
            try:
                await started.wait()
                await change(client, mid, action, video=True)
            finally:
                release.set()
            result = await pending
        assert result.status_code == status
        assert OLDER not in result.text


@pytest.mark.parametrize("action", ["update", "delete", "revoke-and-enable"])
async def test_preference_consumed_before_change_never_reaches_the_chat_answer(action):
    async with preferences() as (client, svc, calls, started, release):
        mid = await add(client, OLDER)
        pending = asyncio.create_task(run(client, svc, "给我一些写作建议"))
        try:
            await asyncio.wait_for(started.wait(), timeout=10)
            assert OLDER in str(calls[0])
            if action == "revoke-and-enable":
                for version, mode in enumerate(("OFF", "ON")):
                    body = dict(expectedVersion=version, mode=mode)
                    (await client.patch("memory-settings", json=body)).raise_for_status()
            else:
                await change(client, mid, action)
        finally:
            release.set()
        path = await pending
        p = await svc.bridge.principal("demo")
        assert_blocked(await settled(svc, p, path.split("/")[-1]))
        assert len(calls) == 1


async def test_edited_preference_invalidates_staged_answer_after_restart(tmp_path):
    calls = []
    conf = settings(
        tmp_path,
        model_url="https://local.invalid",
        model_token="fake",
        model_name="offline",
        share_preferences=True,
    )
    async with agent(calls, conf) as (client, svc):
        p = await svc.bridge.principal("demo")
        mid = await add(client, OLDER)
        rid = await interrupt(svc, p, {"message": "给我一些写作建议"})
        assert OLDER in str(calls[0])
        await change(client, mid, "update")

    async with agent(calls, conf) as (client, svc):
        row = await settled(svc, p, rid)
        assert_blocked(row)
        assert len(calls) == row["snapshot"]["totalModelCalls"] == 1
        assert row["usage"] == 37
        fresh = await run(client, svc, "再给我一些写作建议")
        assert (await client.get(fresh)).json()["status"] == "SUCCEEDED"
        assert len(calls) == 2 and NEWER in str(calls[-1]) and OLDER not in str(calls[-1])
