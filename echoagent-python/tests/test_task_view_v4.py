"""Browser-facing run fields and migration from v3 records."""

import pytest
from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service


@pytest.mark.parametrize("kind,name", [("COMMENT", "评论"), ("DANMAKU", "弹幕")])
def test_draft_component_can_load_confirm_and_reload(tmp_path, kind, name):
    settings = Settings(database="sqlite+aiosqlite:///" + str(tmp_path / "ui.db"))
    auth = {"Authorization": "Bearer demo"}
    with TestClient(build_app(settings), headers=auth) as c:
        message = f"给视频1001生成{name}草稿"
        run = c.post("/api/agent/runs", json=dict(message=message)).raise_for_status().headers["location"]
        assert c.get(run + "/events").text.count("event:DONE") == 1
        snap = c.get(run).json()
        assert snap["status"] == "SUCCEEDED"
        task = snap["task"]
        assert task["originalQuery"] == message and task["runId"] == snap["runId"]
        spec = task["specification"]
        assert spec["type"] == "creator.draft"
        assert spec["conditions"]["kind"] == kind and spec["conditions"]["video_id"] == 1001
        url = run + "/creator-draft"
        preview = c.get(url).raise_for_status().json()
        assert preview["state"] == "DRAFT"
        item = preview["items"][0]
        selection = dict(id=item["id"], text="这段示范很清楚。")
        if kind == "DANMAKU":
            selection["playbackMs"] = item["playbackMs"]
            assert spec["conditions"]["start_ms"] <= item["playbackMs"] < spec["conditions"]["end_ms"]
        value = c.post(url + "/confirm", json={"items": [selection]}).raise_for_status().json()
        assert value["state"] == "PUBLISHED"
    with TestClient(build_app(settings), headers=auth) as c:
        assert c.get(run).json() == snap
        assert c.get(url).json()["state"] == "PUBLISHED"
        assert c.get(url, headers={"Authorization": "Bearer other"}).status_code == 404


async def test_legacy_projection_does_not_rewrite_history_or_trust_missing_basis():
    svc = Service(Settings())
    try:
        await svc.start()
        p = await svc.bridge.principal("demo")
        rid = (await svc.create(p, {"message": "给视频1001生成评论草稿"}, None))["runId"]
        await svc.inflight[rid]
        row = await svc.record(p, rid)
        row["snapshot"]["task"] = None
        accepted = row["snapshot"]["executionPolicy"]
        accepted["semanticsVersion"] = "echovideo-python-v3"
        accepted["business"].pop("feedbackRequireVisual")
        accepted["context"] = {"projectionVersion": "echovideo-v2", "recentMessages": 2}
        await svc.store.put(p.owner, "runs", rid, row)
        svc.restore(row)
        assert (await svc.owned(p, rid))["task"]["specification"]["type"] == "creator.draft"
        assert (await svc.store.get(p.owner, "runs", rid))["snapshot"]["task"] is None
        await svc.store.delete(p.owner, "creator_drafts", rid)
        with pytest.raises(AgentError, match="INVALID_EVIDENCE"):
            await svc.owned(p, rid)
    finally:
        await svc.close()


async def test_policy_change_blocks_unconfirmed_replay(tmp_path):
    db = "sqlite+aiosqlite:///" + str(tmp_path / "resume.db")
    svc = Service(Settings(database=db))
    await svc.start()
    p = await svc.bridge.principal("demo")
    row, _ = await svc.ledger.admit(p, {"message": "给视频1001生成反馈报告"}, None)
    await svc.close()
    restored = Service(Settings(database=db, feedback_require_visual=True))
    try:
        await restored.start()
        snap = await restored.owned(p, row["snapshot"]["runId"])
        assert snap["errorCode"] == "EXECUTION_POLICY_CHANGED"
    finally:
        await restored.close()
