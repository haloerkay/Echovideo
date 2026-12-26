"""Session pages must be current when the last permission check completes."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from echoagent import history, memory, service, storage_relational
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError, Task
from echoagent.ledger import finish


@pytest.fixture(params=[False, True], ids=["documents", "normalized"])
async def site(request):
    app = build_app(Settings(storage_normalized=request.param))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test/api/agent/",
            headers={"Authorization": "Bearer demo"},
        ) as client,
    ):
        svc = app.state.service
        yield svc, await svc.bridge.principal("demo"), client


async def seed(svc, p, count=1, *, expired=(), failed=()):
    ids = []
    sid = None
    for n in range(1, count + 1):
        body = {"message": f"历史提问 {n}"}
        if sid:
            body["sessionId"] = sid
        admitted, _ = await svc.ledger.admit(p, body, None)
        rid, sid = (admitted["snapshot"][key] for key in ("runId", "sessionId"))
        ids.append(rid)
        async with svc.store.transaction() as tx:
            row = await tx.get(p.owner, "runs", rid)
            if n in expired:
                row["meta"]["javaExpiresAt"] = (datetime.now(UTC) - timedelta(days=1)).isoformat()
            if n in failed:
                await finish(tx, p.owner, row, "CANCELLED", "USER_CANCELLED")
            else:
                row["snapshot"]["answer"] = dict(text=f"历史回答 {n}", evidenceIds=[])
                await finish(tx, p.owner, row, "SUCCEEDED", "ANSWER")
    return sid, ids


async def test_expired_turns_filtered_before_limit_and_before_authorization(site, monkeypatch):
    svc, p, http = site
    sid, ids = await seed(svc, p, 30, expired={3, 17, 30}, failed={6, 20, 29})
    visible = [k for k in range(1, 61) if k not in {5, 6, 12, 33, 34, 40, 58, 59, 60}]
    url = f"sessions/{sid}/messages"
    checked = []
    authorize = history.authorized_meta

    async def check(svc, principal, row):
        assert svc.store.current_tx is None
        checked.append(row["snapshot"]["turnSeq"])
        return await authorize(svc, principal, row)

    monkeypatch.setattr(history, "authorized_meta", check)
    for cursor in (61, 58, 57, 34, 33, 13, 6, 5, 3, 2, 1):
        checked.clear()
        expected = [seq for seq in visible if seq < cursor][-50:]
        page = (await http.get(url, params={"before": cursor})).raise_for_status().json()
        assert [item["sequence"] for item in page] == expected
        assert sorted(checked) == sorted({(seq + 1) // 2 for seq in expected})
    assert (await http.get(f"runs/{ids[-1]}")).status_code == 404
    assert (await http.get(url, headers={"Authorization": "Bearer other"})).status_code == 404


async def test_session_deleted_during_permission_check_has_no_stale_text(site, monkeypatch):
    svc, p, http = site
    sid, _ = await seed(svc, p)

    async def delete_after_authorization(svc, principal, row):
        assert svc.store.current_tx is None
        await svc.ledger.delete_session(principal.owner, sid)

    monkeypatch.setattr(history, "authorized_meta", delete_after_authorization)
    response = await http.get(f"sessions/{sid}/messages")
    assert response.status_code == 404 and response.json()["code"] == "SESSION_NOT_FOUND"
    assert "历史" not in response.text


@pytest.mark.parametrize("change", ["deny", "replace", "churn"])
async def test_changed_grant_requires_fresh_authorization(site, monkeypatch, change):
    svc, p, http = site
    sid, ids = await seed(svc, p)
    calls = []

    async def guard(svc, principal, row):
        assert svc.store.current_tx is None
        calls.append(row["meta"].get("videoId"))
        if change == "deny" or (change == "replace" and len(calls) > 1):
            raise AgentError("FORBIDDEN", 403)
        async with svc.store.transaction() as tx:
            current = await tx.get(principal.owner, "runs", ids[0])
            current["meta"]["videoId"] = str(1000 + len(calls))
            await tx.put(principal.owner, "runs", ids[0], current)

    monkeypatch.setattr(history, "authorized_meta", guard)
    response = await http.get(f"sessions/{sid}/messages")
    assert calls == ([None] if change == "deny" else [None, "1001"])
    assert response.status_code == (409 if change == "churn" else 403)
    assert "历史" not in response.text


@pytest.mark.parametrize("after_check", [False, True])
async def test_expiry_during_authorization_reselects_page(site, monkeypatch, after_check):
    svc, p, http = site
    sid, ids = await seed(svc, p, 2)
    start = datetime.now(UTC)

    class Clock(datetime):
        current = start

        @classmethod
        def now(cls, tz):
            return cls.current

    async with svc.store.transaction() as tx:
        row = await tx.get(p.owner, "runs", ids[1])
        row["meta"]["javaExpiresAt"] = (start + timedelta(minutes=1)).isoformat()
        await tx.put(p.owner, "runs", ids[1], row)
    monkeypatch.setattr(service, "datetime", Clock)
    monkeypatch.setattr(storage_relational, "datetime", Clock)
    authorize = history.authorized_meta

    async def check(svc, principal, row):
        if not after_check:
            Clock.current = start + timedelta(minutes=1)
        await authorize(svc, principal, row)
        Clock.current = start + timedelta(minutes=1)

    monkeypatch.setattr(history, "authorized_meta", check)
    result = (await http.get(f"sessions/{sid}/messages")).raise_for_status().json()
    assert [item["sequence"] for item in result] == [1, 2]


HIDDEN = "[先前视频结果当前无权限，已隐藏]"
PRIVATE = "只在记忆里出现的木棉花"


async def submit(svc, p, message, sid=None):
    body = {"message": message}
    if sid:
        body["sessionId"] = sid
    snap = await svc.create(p, body, None)
    if worker := svc.inflight.get(snap["runId"]):
        await worker
    return await svc.store.get(p.owner, "runs", snap["runId"])


async def overview(svc, p, http):
    payload = dict(
        expectedVersion=0, content=dict(scope=dict(type="USER", key="self"), kind="PROFILE", text=PRIVATE)
    )
    receipt = (
        await http.post("memories", json=payload, headers={"Idempotency-Key": "profile"})
    ).raise_for_status()
    row = await submit(svc, p, "查看我的记忆")
    assert PRIVATE in row["snapshot"]["answer"]["text"]
    return row["snapshot"], receipt.json()["id"]


@pytest.mark.parametrize("action", ["delete", "edit", "off", "reset", "reopen", "expired"])
async def test_only_consumed_assistant_text_is_hidden_on_memory_change(site, action):
    svc, p, http = site
    original, mid = await overview(svc, p, http)
    sid, rid = original["sessionId"], original["runId"]
    await submit(svc, p, "你能做什么", sid)
    url = f"sessions/{sid}/messages"
    page = (await http.get(url)).raise_for_status().json()
    assert len(page) == 4 and PRIVATE in page[1]["text"]
    key = {"Idempotency-Key": "change"}
    if action == "delete":
        (await http.delete(f"memories/{mid}?expectedVersion=1", headers=key)).raise_for_status()
    elif action == "edit":
        body = dict(
            expectedVersion=1,
            content=dict(scope=dict(type="USER", key="self"), kind="PROFILE", text="新内容"),
        )
        (await http.patch(f"memories/{mid}", json=body, headers=key)).raise_for_status()
    elif action == "reset":
        (await http.post("memories/reset", headers=key)).raise_for_status()
    elif action == "expired":
        async with svc.store.transaction() as tx:
            item = await tx.get(p.owner, "memory", mid)
            item["content"]["expiresAt"] = (datetime.now(UTC) - timedelta(days=1)).isoformat()
            await tx.put(p.owner, "memory", mid, item)
    else:
        (await http.patch("memory-settings", json=dict(mode="OFF", expectedVersion=0))).raise_for_status()
        if action == "reopen":
            (await http.patch("memory-settings", json=dict(mode="ON", expectedVersion=1))).raise_for_status()
    page[1]["text"] = HIDDEN
    assert (await http.get(url)).raise_for_status().json() == page
    assert (await http.get(url + "?before=2")).json() == page[:1]
    assert PRIVATE in (await svc.store.get(p.owner, "runs", rid))["messages"][1]["text"]
    usage = (await http.get(f"runs/{rid}/memory")).raise_for_status().json()
    # Java MemoryLedger.historyAllowed requires the original consent epoch
    # even when the same memory item becomes readable again in the editor.
    assert usage["items"][0]["available"] is False
    assert "content" not in usage["items"][0]
    if action == "reopen":
        current = (await http.get(f"memories/{mid}")).raise_for_status().json()
        assert current["content"]["text"] == PRIVATE


@pytest.mark.parametrize("legacy", [False, True])
async def test_erased_memory_not_searchable_or_reexposed_through_history_copies(site, legacy):
    svc, p, http = site
    original, _ = await overview(svc, p, http)
    sid = original["sessionId"]
    for _ in range(2):
        row = await submit(svc, p, "查看聊天记录", sid)
        assert PRIVATE in row["snapshot"]["answer"]["text"]
        assert len(row["meta"]["historyMemory"]) == 1
        assert PRIVATE not in str(row["meta"]["historyMemory"])
        if legacy:
            del row["meta"]["historyMemory"]
            await svc.store.put(p.owner, "runs", row["snapshot"]["runId"], row)
    (await http.post("memories/reset", headers={"Idempotency-Key": "reset"})).raise_for_status()
    page = (await http.get(f"sessions/{sid}/messages")).raise_for_status().json()
    assert [m["text"] for m in page[1::2]] == [HIDDEN] * 3
    current = await submit(svc, p, "你能做什么", sid)
    task = Task(current["snapshot"]["runId"], sid, p, "查看聊天记录", {}, datetime.now(UTC).date())
    assert not (await history.read_history(svc, task, query=PRIVATE))["messages"]
    assert [m["sequence"] for m in (await history.read_history(svc, task))["messages"]] == [1, 3, 5]


async def test_copy_rechecks_memory_in_delivery_transaction(site, monkeypatch):
    svc, p, http = site
    original, _ = await overview(svc, p, http)
    deliver = svc.ledger.deliver

    async def reset_before_delivery(*args, **kwargs):
        (await http.post("memories/reset", headers={"Idempotency-Key": "reset"})).raise_for_status()
        return await deliver(*args, **kwargs)

    monkeypatch.setattr(svc.ledger, "deliver", reset_before_delivery)
    row = await submit(svc, p, "查看聊天记录", original["sessionId"])
    assert row["snapshot"]["errorCode"] == "MEMORY_CONTEXT_CHANGED"
    assert row["snapshot"]["answer"] is None
    assert PRIVATE not in str(row["messages"])


async def test_plain_messages_and_user_only_page_skip_memory_queries(site, monkeypatch):
    svc, p, http = site
    original, _ = await overview(svc, p, http)
    sid, _ = await seed(svc, p, count=3)

    async def forbidden(*args):
        pytest.fail("a page without consumed memory must not read account settings")

    monkeypatch.setattr(memory, "settings", forbidden)
    assert len((await http.get(f"sessions/{sid}/messages")).raise_for_status().json()) == 6
    assert (
        len((await http.get(f"sessions/{original['sessionId']}/messages?before=2")).raise_for_status().json())
        == 1
    )
