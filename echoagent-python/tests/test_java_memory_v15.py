"""Original Java run/selection boundaries survive the read-only import."""

import json
from uuid import uuid4

import httpx
import pytest
from test_java_migration_v13 import DELETED, MID, RID, SCOPE, SID, P, fixture_data
from test_memory_sources_v15 import importing

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.message_visibility import HIDDEN


def fixture(root):
    data = fixture_data(root)
    data["memory_run"] = [
        dict(
            **SCOPE,
            memory_seq=4,
            consent_epoch=7,
            erase_epoch=2,
            mode="ON",
            consumed=1,
            selected_json=json.dumps([dict(id=MID, version=3, sequence=3, initial=True)]),
            pending_json={"compaction_refs": [], "pending": "never-transfer-this"},
        )
    ]
    return data


@pytest.mark.parametrize(
    "scenario",
    ["current", "oldConsent", "oldErase", "companionDeleted", "duplicate", "empty", "video", "modeOff"],
)
async def test_readback_and_revoke(tmp_path, monkeypatch, scenario):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    data = fixture(tmp_path)
    record = data["memory_run"][0]
    refs = json.loads(record["selected_json"])
    if scenario == "oldConsent":
        record["consent_epoch"] -= 1
    if scenario == "oldErase":
        record["erase_epoch"] -= 1
    if scenario == "modeOff":
        data["memory_account"][0]["mode"] = "OFF"
    if scenario == "companionDeleted":
        refs.append(dict(id=DELETED, version=1))
    if scenario == "duplicate":
        refs.append(dict(id=MID, version=3, initial=False))
    if scenario == "empty":
        refs.clear()
        record["consumed"] = 0
    if scenario == "video":
        data["memory_revision"][0].update(scope_type="VIDEO", scope_key="1001")
    record["selected_json"] = json.dumps(refs)
    async with importing(tmp_path, data) as (store, load, url):
        report = await load()
        assert report == await load(False)
        assert report["counts"]["memory_boundaries"] == 1
        row = await store.get(P.owner, "runs", RID)
        assert "never-transfer-this" not in json.dumps(row)
        if scenario == "video":
            assert row["meta"]["memoryRefs"][0]["videoId"] == "1001"
    app = build_app(Settings(database=url, storage_normalized=True))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://local/api/agent/",
            headers={"Authorization": "Bearer demo-alice"},
            transport=httpx.ASGITransport(app=app),
        ) as c,
    ):
        usage = f"runs/{RID}/memory"
        messages = f"sessions/{SID}/messages"
        assert (await c.get(usage, headers={"Authorization": "Bearer demo-bob"})).status_code == 404
        result = (await c.get(usage)).raise_for_status().json()
        assert result["snapshotSequence"] == 4
        items = result["items"]
        hidden = scenario in {"oldConsent", "oldErase", "companionDeleted", "modeOff"}
        assert len(items) == len({ref["id"] for ref in refs})
        if refs:
            assert items[0]["initial"] and items[0]["version"] == 3
        for item in items:
            assert item["available"] is (not hidden)
            assert ("content" in item) is (not hidden)
        page = (await c.get(messages)).raise_for_status().json()
        assert page[0]["text"] == data["message"][0]["content"]
        assert page[1]["text"] == (HIDDEN if hidden else data["message"][1]["content"])
        if scenario == "current":
            async with app.state.service.store.transaction() as tx:
                conf = await tx.get(P.owner, "prefs", "memory")
                conf["eraseEpoch"] += 1
                await tx.put(P.owner, "prefs", "memory", conf)
            assert (await c.get(messages)).json()[1]["text"] == HIDDEN
            assert not (await c.get(usage)).json()["items"][0]["available"]


@pytest.mark.parametrize(
    "fault",
    [
        "foreign",
        "orphan",
        "session",
        "video",
        "compaction",
        "wrongshape",
        "missing",
        "early",
        "future",
        "unknown",
        "pending",
        "consent",
        "mode",
        "sequence",
        "duplicate",
        "long",
        "extra",
        "boolean",
    ],
)
async def test_invalid_selection_rolls_back_everything(tmp_path, fault):
    data = fixture(tmp_path)
    r = data["memory_run"][0]
    if fault == "video":
        data["memory_revision"][0].update(scope_type="VIDEO", scope_key="2001")
    elif fault == "duplicate":
        r["selected_json"] = '[{"id":"' + MID + '","version":1,"version":3}]'
    elif fault in {"early", "future", "unknown", "extra", "boolean", "missing", "long"}:
        ref = dict(id=MID, version=3)
        ref.update(
            {
                "early": dict(sequence=2),
                "future": dict(sequence=5),
                "unknown": dict(id=str(uuid4())),
                "extra": dict(text="secret"),
                "boolean": dict(version=True),
                "missing": dict(version=1),
            }.get(fault, {})
        )
        r["selected_json"] = json.dumps([ref] * (257 if fault == "long" else 1))
    else:
        r.update(
            {
                "foreign": dict(owner_user_id="other"),
                "orphan": dict(run_id=str(uuid4())),
                "session": dict(session_id=str(uuid4())),
                "compaction": dict(pending_json={"compaction_refs": [str(uuid4())]}),
                "wrongshape": dict(selected_json="{}"),
                "pending": dict(consumed=0),
                "consent": dict(consent_epoch=9),
                "mode": dict(mode="OFF"),
                "sequence": dict(memory_seq=-1),
            }[fault]
        )
    async with importing(tmp_path, data) as (store, load, _):
        with pytest.raises(AgentError) as failure:
            await load()
        assert failure.value.status == 409
        assert not await store.get(P.owner, "runs", RID)
