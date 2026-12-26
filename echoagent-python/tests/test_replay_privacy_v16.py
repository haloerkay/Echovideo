"""A run is one permission boundary even when delivered through a replay or a transcript copy."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from test_message_history_v15 import HIDDEN, PRIVATE, submit
from test_message_history_v15 import site as site

from echoagent import telemetry
from echoagent.contracts import AgentError
from echoagent.ledger import fingerprint
from echoagent.sse_hub import RunEvents
from echoagent.storage_relational import RelationalTx
from echoagent.trace_ops import TraceOps

KEY = {"Idempotency-Key": "read-private"}
BODY = {"message": "查看我的记忆"}


@pytest.fixture
async def protected(site):
    svc, p, http = site
    payload = dict(
        expectedVersion=0, content=dict(scope=dict(type="USER", key="self"), kind="PROFILE", text=PRIVATE)
    )
    saved = (
        await http.post("memories", json=payload, headers={"Idempotency-Key": "save"})
    ).raise_for_status()
    response = (await http.post("runs", json=BODY, headers=KEY)).raise_for_status()
    rid = response.json()["runId"]
    if worker := svc.inflight.get(rid):
        await worker
    row = await svc.store.get(p.owner, "runs", rid)
    assert PRIVATE in row["snapshot"]["answer"]["text"]
    return row, saved.json()["id"]


async def revoke(site, mid, action="delete"):
    svc, p, http = site
    key = {"Idempotency-Key": "revoke"}
    if action == "delete":
        (await http.delete(f"memories/{mid}?expectedVersion=1", headers=key)).raise_for_status()
    elif action == "edit":
        content = dict(scope=dict(type="USER", key="self"), kind="PROFILE", text="改后的记忆")
        (
            await http.patch(f"memories/{mid}", json=dict(content=content, expectedVersion=1), headers=key)
        ).raise_for_status()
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


def denied(response):
    assert response.status_code == 409, response.status_code
    assert response.json()["code"] == "MEMORY_CONTEXT_CHANGED"
    assert PRIVATE not in response.text


@pytest.mark.parametrize("action", ["delete", "edit", "off", "reset", "reopen", "expired"])
async def test_revoke_closes_all_replay_surfaces_without_redispatch(site, protected, action, monkeypatch):
    svc, p, http = site
    row, mid = protected
    snap = row["snapshot"]
    rid, sid, tid = snap["runId"], snap["sessionId"], snap["traceId"]
    url = f"runs/{rid}"
    for response in (
        await http.get(url),
        await http.post("runs", json=BODY, headers=KEY),
        await http.post(url + "/cancel"),
    ):
        assert response.raise_for_status().json()["answer"] == snap["answer"]
    assert (await http.get(f"traces/{tid}")).status_code == 200
    events = (await http.get(url + "/events")).raise_for_status().text
    assert events.count("event:DONE\n") == 1
    await revoke(site, mid, action)

    def forbid(*args, **kwargs):
        pytest.fail("a stale replay cannot schedule or reconnect a run")

    monkeypatch.setattr(svc, "reconnect", forbid)
    denied(await http.post("runs", json=BODY, headers=KEY))
    denied(await http.post(url + "/cancel"))
    for route in (
        url,
        url + "/artifacts",
        url + "/evidence/nonexistent",
        f"traces/{tid}",
        f"traces/{tid}/records",
        url + "/trace-payloads/missing/input/1/" + "a" * 64,
    ):
        denied(await http.get(route))
    tail = len(row["events"])
    for cursor in (0, 1, tail, tail + 1):
        denied(await http.get(url + "/events", headers={"Last-Event-ID": str(cursor)}))
    assert not svc.sse._listeners
    assert (await http.post("runs", json={"message": "另一个问题"}, headers=KEY)).json()[
        "code"
    ] == "IDEMPOTENCY_CONFLICT"
    for route in (url, url + "/events", f"traces/{tid}", url + "/memory"):
        assert (await http.get(route, headers={"Authorization": "Bearer other"})).status_code == 404
    page = (await http.get(f"sessions/{sid}/messages")).raise_for_status().json()
    assert [msg["text"] for msg in page] == [BODY["message"], HIDDEN]
    usage = (await http.get(url + "/memory")).raise_for_status().json()
    assert usage["items"][0]["available"] is False and PRIVATE not in str(usage)
    assert (await svc.store.get(p.owner, "runs", rid))["snapshot"] == snap


@pytest.mark.parametrize("sent", [0, 1])
async def test_slow_headers_and_backpressure_recheck_before_next_frame(site, protected, sent):
    svc, p, _ = site
    row, mid = protected
    rid = row["snapshot"]["runId"]
    stream = RunEvents(None, svc, p, rid, 0)
    stream.first = await svc.stream_page(p, rid, 0)
    stream.deadline = float("inf")
    if sent:
        assert (await anext(stream.body_iterator)).startswith("id:1\n")
    await revoke(site, mid)
    assert [frame async for frame in stream.body_iterator] == []


async def test_website_revocation_while_sending_headers_stops_first_protected_frame(
    site, protected, monkeypatch
):
    svc, p, _ = site
    row, _ = protected
    rid = row["snapshot"]["runId"]
    stream = RunEvents(None, svc, p, rid, 0)
    stream.first = await svc.stream_page(p, rid, 0)
    stream.deadline = float("inf")
    checked = []

    async def expired(request):
        assert svc.store.current_tx is None
        checked.append(request)
        raise AgentError("UNAUTHORIZED", 401)

    monkeypatch.setattr(svc.bridge, "base_url", "http://localhost.invalid")
    monkeypatch.setattr(svc, "authenticate", expired)
    assert [frame async for frame in stream.body_iterator] == []
    assert checked == [None]


async def test_cancel_rechecks_when_delivery_already_won(site, protected, monkeypatch):
    svc, _, http = site
    row, mid = protected
    stop = svc.ledger.stop

    async def race(*args, **kwargs):
        result = await stop(*args, **kwargs)
        await revoke(site, mid)
        return result

    monkeypatch.setattr(svc.ledger, "stop", race)
    denied(await http.post(f"runs/{row['snapshot']['runId']}/cancel"))


async def copy_history(site, protected, legacy):
    svc, p, _ = site
    row, _ = protected
    sid = row["snapshot"]["sessionId"]
    for _ in range(2):
        row = await submit(svc, p, "查看聊天记录", sid)
        assert PRIVATE in row["snapshot"]["answer"]["text"]
        if legacy:
            del row["meta"]["historyMemory"]
            del row["meta"]["historyGrantVersion"]
            await svc.store.put(p.owner, "runs", row["snapshot"]["runId"], row)
    return row


@pytest.mark.parametrize("legacy", [False, True])
async def test_history_copy_sse_only_projects_grants_in_normalized_store(
    site, protected, legacy, monkeypatch
):
    svc, p, http = site
    row = await copy_history(site, protected, legacy)
    rid = row["snapshot"]["runId"]
    url = f"runs/{rid}/events"
    if svc.store.normalized:
        async with svc.store.transaction() as tx:
            projected = await tx.history_source(p.owner, rid)
            assert projected.keys() == {"snapshot", "meta", "tools", "previous", "memoryEpochs", "phase"}
            assert PRIVATE not in str(projected)
            assert await tx.history_source(p.owner, "nonexistent") is None

        async def forbid(*args, **kwargs):
            pytest.fail("the SSE cursor must not load complete runs from either the target or its ancestors")

        monkeypatch.setattr(RelationalTx, "_load", forbid)
    replay = (await http.get(url, headers={"Last-Event-ID": "1"})).raise_for_status().text
    assert replay.startswith("id:2\n") and replay.count("event:DONE\n") == 1
    await revoke(site, protected[1], "reopen")
    denied(await http.get(url, headers={"Last-Event-ID": "1"}))


@pytest.mark.parametrize("legacy", [False, True])
async def test_stale_history_copy_cannot_reenter_trace_outbox(site, protected, legacy, tmp_path):
    svc, p, http = site
    row = await copy_history(site, protected, legacy)
    rid = row["snapshot"]["runId"]
    svc.settings = replace(svc.settings, trace_dir=str(tmp_path))
    row["exportTrace"] = True
    async with svc.store.transaction() as tx:
        await tx.put(p.owner, "runs", rid, row)
        await telemetry._quarantine(tx, rid, 5, "HTTP_STATUS", owner=p.owner, row=row)
    marker = await svc.store.get(*telemetry.DEAD, rid)
    audit = await svc.store.get(p.owner, telemetry.REPLAY, rid)
    assert marker and audit["count"] == 0
    await revoke(site, protected[1], "reset")
    denied(await http.get(f"runs/{rid}"))
    denied(await http.get(f"traces/{row['snapshot']['traceId']}"))
    with pytest.raises(AgentError) as caught:
        await TraceOps(svc, p).replay(run_id=rid)
    assert caught.value.code == "MEMORY_CONTEXT_CHANGED"
    assert await svc.store.get(*telemetry.DEAD, rid) == marker
    assert await svc.store.get(*telemetry.OUTBOX, rid) is None
    assert await svc.store.get(p.owner, telemetry.REPLAY, rid) == audit


@pytest.mark.parametrize("change", ["delete", "edit", "metadata"])
async def test_permission_changes_while_authorizing_page(site, protected, monkeypatch, change):
    svc, p, http = site
    row, mid = protected
    rid = row["snapshot"]["runId"]
    original = svc.check_meta

    async def race(principal, meta):
        await original(principal, meta)
        assert svc.store.current_tx is None
        if change == "delete":
            await svc.ledger.delete_session(p.owner, row["snapshot"]["sessionId"])
        elif change == "metadata":
            row["meta"]["videoId"] = "2001"
            await svc.store.put(p.owner, "runs", rid, row)
        else:
            await revoke(site, mid, "edit")

    monkeypatch.setattr(svc, "check_meta", race)
    response = await http.get(f"runs/{rid}")
    assert PRIVATE not in response.text
    if change == "delete":
        assert response.status_code == 404
    elif change == "metadata":
        assert response.status_code == 409 and response.json()["code"] == "STORAGE_VERSION_CONFLICT"
    else:
        denied(response)


async def test_archived_draft_cannot_bypass_memory_recheck(site, protected):
    svc, p, http = site
    row, mid = protected
    rid = row["snapshot"]["runId"]
    draft = dict(
        runId=rid,
        tenantId=p.tenant,
        userId=p.user,
        videoId="1001",
        kind="COMMENT",
        state="DRAFT",
        items=[{"id": "1", "text": PRIVATE}],
        basis={},
    )
    row["javaHistory"] = dict(draft=draft, draftHash=fingerprint(draft))
    await svc.store.put(p.owner, "runs", rid, row)
    url = f"runs/{rid}/creator-draft"
    assert (await http.get(url)).raise_for_status().json() == draft
    await revoke(site, mid)
    denied(await http.get(url))
    denied(await http.post(url + "/confirm", json=dict(items=[])))
