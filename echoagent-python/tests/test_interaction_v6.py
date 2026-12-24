"""The user must explicitly retry a frozen batch after an uncertain publication."""

import asyncio
from copy import deepcopy

import httpx
import pytest

from echoagent import interaction
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service


@pytest.fixture
async def preview(tmp_path):
    svc = Service(Settings(database=f"sqlite+aiosqlite:///{tmp_path / 'drafts.db'}"))
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        run = await svc.create(p, {"message": "根据观众反馈为视频1001写弹幕草稿"}, None)
        rid = run["runId"]
        if task := svc.inflight.get(rid):
            await task
        draft = await svc.store.get(p.owner, "creator_drafts", rid)
        yield svc, p, rid, [dict(draft["items"][1], text="剪辑节奏很舒服", playbackMs=3)]
    finally:
        await svc.close()


@pytest.mark.parametrize("failure", ["BUSINESS_TIMEOUT", "FORBIDDEN", "cancel"])
async def test_waiters_never_turn_into_publish_retries(preview, monkeypatch, failure):
    svc, p, rid, chosen = preview
    entered, resume = asyncio.Event(), asyncio.Event()
    calls = []

    async def publish(principal, batch):
        calls.append(batch)
        entered.set()
        await resume.wait()
        raise AgentError(failure, 503 if failure == "BUSINESS_TIMEOUT" else 403)

    monkeypatch.setattr(svc.bridge, "publish", publish)
    first = asyncio.create_task(interaction.confirm(svc, p, rid, chosen))
    await asyncio.wait_for(entered.wait(), timeout=5)
    waiting = [asyncio.create_task(interaction.confirm(svc, p, rid, chosen)) for _ in range(2)]
    await asyncio.sleep(0)
    if failure == "cancel":
        first.cancel()
    resume.set()
    result, *rest = await asyncio.gather(first, *waiting, return_exceptions=True)
    if failure == "cancel":
        assert isinstance(result, asyncio.CancelledError)
    else:
        assert result.code == failure
    assert len(calls) == 1
    assert all(error.status == 409 and error.code == "DRAFT_CONFLICT" for error in rest)
    draft = await svc.store.get(p.owner, "creator_drafts", rid)
    assert draft["state"] == ("DRAFT" if failure == "FORBIDDEN" else "PUBLISHING")
    assert draft["receipt"] is None and draft["confirmed"] == calls[0]
    assert draft["items"] == chosen and list(draft["basis"]["itemTopics"]) == [chosen[0]["id"]]


async def test_double_click_with_delayed_authentication(preview, monkeypatch):
    svc, p, rid, chosen = preview
    entered, authenticating, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []
    authenticate = svc.authenticate

    async def delayed(request):
        if request.headers.get("X-Delayed"):
            authenticating.set()
            await release.wait()
        return await authenticate(request)

    async def publish(principal, batch):
        calls.append(batch)
        entered.set()
        await asyncio.wait_for(authenticating.wait(), timeout=5)
        if len(calls) == 1:
            raise AgentError("BUSINESS_TIMEOUT", 503)

    monkeypatch.setattr(svc, "authenticate", delayed)
    monkeypatch.setattr(svc.bridge, "publish", publish)
    app = build_app()
    app.state.service = svc
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": "Bearer " + p.token},
    ) as web:
        path = f"/api/agent/runs/{rid}/creator-draft"
        url = path + "/confirm"
        body = {"items": chosen}
        first = asyncio.create_task(web.post(url, json=body))
        await asyncio.wait_for(entered.wait(), timeout=5)
        waiter = asyncio.create_task(web.post(url, json=body, headers={"X-Delayed": "1"}))
        assert (await first).status_code == 503
        release.set()
        assert (await waiter).status_code == 409
        frozen = await web.get(path)
        assert frozen.json()["state"] == "PUBLISHING" and frozen.headers["Cache-Control"] == "no-store"
        assert "confirmed" not in frozen.json() and "receipt" not in frozen.json()
        assert len(calls) == 1
        assert (await web.post(url, json=body)).json()["state"] == "PUBLISHED"
        assert len(calls) == 2 and calls[0] == calls[1]


async def test_retry_requires_intact_batch_and_matching_evidence(preview, monkeypatch):
    svc, p, rid, chosen = preview
    ref = p.owner, "creator_drafts", rid
    calls = []

    async def publish(principal, batch):
        calls.append(batch)
        raise AgentError("BUSINESS_TIMEOUT", 503)

    monkeypatch.setattr(svc.bridge, "publish", publish)
    with pytest.raises(AgentError, match="BUSINESS_TIMEOUT"):
        await interaction.confirm(svc, p, rid, chosen)
    frozen = await svc.store.get(*ref)
    for path, value in [
        (["state"], "UNKNOWN"),
        (["state"], "PUBLISHED"),
        (["receipt"], {"published": True, "demo": True}),
        (["confirmed"], None),
        (["confirmed", "videoId"], "1002"),
        (["confirmed", "items", 0, "text"], "不同的内容"),
        (["confirmed", "items", 0, "playbackMs"], 3.0),
        (["interval", 1], frozen["interval"][1] + 1),
        (["basis", "videoEvidenceId"], "unknown"),
        (["basis", "itemTopics", chosen[0]["id"]], "unknown"),
    ]:
        broken = deepcopy(frozen)
        node = broken
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value
        await svc.store.put(*ref, broken)
        with pytest.raises(AgentError, match="DRAFT_CONFLICT"):
            await interaction.confirm(svc, p, rid, chosen)
        assert await svc.store.get(*ref) == broken
    assert len(calls) == 1


@pytest.mark.parametrize("already_saved", [False, True])
async def test_receipt_compare_and_swap_miss_reloads_the_exact_record(preview, monkeypatch, already_saved):
    svc, p, rid, chosen = preview
    calls = []
    replace = svc.store.replace

    async def publish(principal, batch):
        calls.append(batch)

    async def miss(owner, namespace, key, old, new):
        if namespace == "creator_drafts" and new["state"] == "PUBLISHED":
            if already_saved:
                assert await replace(owner, namespace, key, old, new)
            return False
        return await replace(owner, namespace, key, old, new)

    monkeypatch.setattr(svc.bridge, "publish", publish)
    monkeypatch.setattr(svc.store, "replace", miss)
    if already_saved:
        assert (await interaction.confirm(svc, p, rid, chosen))["state"] == "PUBLISHED"
    else:
        with pytest.raises(AgentError, match="DRAFT_CONFLICT"):
            await interaction.confirm(svc, p, rid, chosen)
    draft = await svc.store.get(p.owner, "creator_drafts", rid)
    assert draft["state"] == ("PUBLISHED" if already_saved else "PUBLISHING")
    assert len(calls) == 1 and draft["confirmed"] == calls[0]


async def test_queued_request_must_reauthorize_even_after_success(preview, monkeypatch):
    svc, p, rid, chosen = preview
    entered, resume = asyncio.Event(), asyncio.Event()
    calls = []

    async def publish(principal, batch):
        calls.append(batch)
        entered.set()
        await resume.wait()

    async def revoked(*args, **kwargs):
        raise AgentError("FORBIDDEN", 403)

    monkeypatch.setattr(svc.bridge, "publish", publish)
    first = asyncio.create_task(interaction.confirm(svc, p, rid, chosen))
    await asyncio.wait_for(entered.wait(), timeout=5)
    waiting = asyncio.create_task(interaction.confirm(svc, p, rid, chosen))
    await asyncio.sleep(0)
    monkeypatch.setattr(svc.bridge, "require", revoked)
    resume.set()
    assert (await first)["state"] == "PUBLISHED"
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await waiting
    assert len(calls) == 1
