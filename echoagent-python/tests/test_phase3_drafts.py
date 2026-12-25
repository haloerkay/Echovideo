"""A5. Check the actual draft preview, then replace one stage at a time."""

import pytest
from test_checkpoints_v6 import interrupt, settings, settled
from test_guard_planning_v7 import demo as demo

from echoagent import interaction, video
from echoagent.contracts import AgentError
from echoagent.service import Service

PROMPT = "为视频1001第2～6秒生成一条弹幕草稿"
WITH_COMMENTS = "只根据昨天的评论，" + PROMPT


@pytest.fixture
def preview(demo, monkeypatch):
    _, svc, _ = demo
    assert not svc.allow_publish
    monkeypatch.setattr(svc.bridge, "publish", lambda *_: pytest.fail("No publication during preview"))
    return demo


async def rejected(preview, message, error, *, staged=False):
    run, svc, p = preview
    row = await run(message)
    snap = row["snapshot"]
    assert (snap["status"], snap["errorCode"]) == ("FAILED", error)
    assert not snap["answer"] and not row["evidence"] and not snap["task"]
    events = [event["type"] for event in row["events"]]
    assert events.count("DONE") == 1 and events[-1] == "DONE"
    assert not {"TEXT_DELTA", "ANSWER", "ARTIFACT_READY"}.intersection(events)
    if not staged:
        assert not await svc.store.get(p.owner, "creator_drafts", snap["runId"])
    with pytest.raises(AgentError, match="DRAFT_NOT_READY"):
        await interaction._owned(svc, p, snap["runId"])


@pytest.mark.parametrize("message", [PROMPT, WITH_COMMENTS])
async def test_single_preview_and_its_sources_belong_to_this_run(preview, message):
    run, svc, p = preview
    row = await run(message)
    snap = row["snapshot"]
    rid = snap["runId"]
    assert snap["status"] == "SUCCEEDED"
    assert snap["task"]["specification"]["conditions"] == {
        "video_id": 1001,
        "kind": "DANMAKU",
        "start_ms": 2000,
        "end_ms": 6000,
    }
    draft = await interaction._owned(svc, p, rid)
    assert draft["state"] == "DRAFT" and not draft["confirmed"] and not draft["receipt"]
    assert draft["interval"] == [2000, 6000] and draft["items"] == draft["original"]
    (item,) = draft["items"]
    assert 2000 <= item["playbackMs"] < 6000
    assert [r["id"] for r in row["evidence"]] == snap["answer"]["evidenceIds"]
    for receipt in row["evidence"]:
        assert receipt["runId"] == rid and receipt["owner"]["videoIds"] == [1001]
        assert (receipt["owner"]["tenantId"], receipt["owner"]["userId"]) == (p.tenant, p.user)
    basis = draft["basis"]
    assert basis["videoEvidenceId"] == row["evidence"][0]["id"]
    if message == PROMPT:
        assert len(row["evidence"]) == 1 and not basis["itemTopics"] and not basis["feedbackEvidenceId"]
    else:
        feedback = row["evidence"][1]
        assert basis["feedbackEvidenceId"] == feedback["id"]
        assert feedback["feedback"]["request"]["sources"] == ["COMMENT"]
        assert basis["itemTopics"][item["id"]] in {t["id"] for t in feedback["feedback"]["topics"]}
    with pytest.raises(AgentError, match="RUN_NOT_FOUND"):
        await interaction._owned(svc, await svc.bridge.principal("other"), rid)


@pytest.mark.parametrize("time", [1999, 2000, 5999, 6000, 2000.0, True])
async def test_half_open_millisecond_range(preview, monkeypatch, time):
    async def suggestion(*args):
        return [{"text": "这一幕", "playback_ms": time}]

    monkeypatch.setattr(interaction, "_propose", suggestion)
    if type(time) is not int or not 2000 <= time < 6000:
        return await rejected(preview, PROMPT, "INVALID_DRAFT")
    run, svc, p = preview
    row = await run(PROMPT)
    draft = await interaction._owned(svc, p, row["snapshot"]["runId"])
    assert draft["items"][0]["playbackMs"] == time


@pytest.mark.parametrize("change", ["shift", "tenant"])
async def test_foreign_or_shifted_material_rejected_before_suggestions(preview, monkeypatch, change):
    analyze = video.analyze

    async def replaced(svc, p, vid, start, end, **kwargs):
        if change == "shift":
            start, end = 3000, 7000
        facts = await analyze(svc, p, vid, start, end, **kwargs)
        if change == "tenant":
            facts["tenantId"] = "another-tenant"
        return facts

    monkeypatch.setattr(video, "analyze", replaced)
    monkeypatch.setattr(interaction, "_propose", lambda *_: pytest.fail("Checked before generation"))
    await rejected(preview, PROMPT, "INVALID_EVIDENCE")


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("clip", "INVALID_EVIDENCE"),
        ("insert_topic", "INVALID_EVIDENCE"),
        ("unknown_topic", "INVALID_DRAFT"),
        ("extra_item", "INVALID_DRAFT"),
    ],
)
async def test_suggestions_cannot_expand_the_confirmed_selection(preview, monkeypatch, change, error):
    _, _, p = preview

    async def suggest(svc, message, kind, facts, feedback, count):
        item = {"text": "这一幕", "playback_ms": 3500}
        if change == "clip":
            facts.update(await video.analyze(svc, p, "1001", 3000, 7000))
        elif change == "extra_item":
            return [item, dict(item, text="额外一条")]
        else:
            item["feedback_topic_id"] = "unverified"
            if change == "insert_topic":
                feedback["topics"].append({"id": "unverified", "title": "未授权", "representatives": []})
        return [item]

    monkeypatch.setattr(interaction, "_propose", suggest)
    await rejected(preview, WITH_COMMENTS if "topic" in change else PROMPT, error)


async def test_replaced_staged_preview_cannot_add_a_second_item(preview, monkeypatch):
    _, svc, _ = preview
    commit = svc.ledger.deliver

    async def swap(p, rid, out, *args, **kw):
        key = (p.owner, "creator_drafts", rid)
        draft = await svc.store.get(*key)
        for name in ("items", "original"):
            draft[name].append(dict(draft[name][0], id="99", text="第二条"))
        await svc.store.put(*key, draft)
        return await commit(p, rid, out, *args, **kw)

    monkeypatch.setattr(svc.ledger, "deliver", swap)
    await rejected(preview, PROMPT, "INVALID_DRAFT", staged=True)


@pytest.mark.parametrize("what", ["tenant", "run", "owner_access", "topic"])
async def test_preview_rechecks_persisted_evidence(preview, what):
    run, svc, p = preview
    row = await run(WITH_COMMENTS)
    rid = row["snapshot"]["runId"]
    receipt = row["evidence"][1]
    if what == "tenant":
        receipt["owner"]["tenantId"] = "another-tenant"
    elif what == "run":
        receipt["runId"] = "another-run"
    elif what == "owner_access":
        receipt["owner"]["videoIds"] = []
    else:
        receipt["feedback"]["topics"][0]["title"] = "替换后的主题"
    await svc.store.put(p.owner, "runs", rid, row)
    with pytest.raises(AgentError, match="DRAFT_CONFLICT"):
        await interaction._owned(svc, p, rid)


async def test_a_different_tenants_receipt_cannot_be_adopted_at_commit(preview, monkeypatch):
    _, svc, _ = preview
    commit = svc.ledger.deliver

    async def borrow(p, rid, out, *args, **kw):
        out.evidence[0]["owner"] = {"tenantId": "another-tenant", "userId": p.user, "videoIds": [1001]}
        return await commit(p, rid, out, *args, **kw)

    monkeypatch.setattr(svc.ledger, "deliver", borrow)
    await rejected(preview, PROMPT, "INVALID_EVIDENCE", staged=True)


async def test_prior_preview_without_bindings_still_checks_creator(preview):
    run, svc, p = preview
    row = await run(PROMPT)
    rid = row["snapshot"]["runId"]
    row["meta"].pop("draftPreviewHash")
    row["meta"].pop("draftMaterialHash")
    await svc.store.put(p.owner, "runs", rid, row)
    assert (await interaction._owned(svc, p, rid))["state"] == "DRAFT"
    row["evidence"][0]["owner"]["userId"] = "another-user"
    await svc.store.put(p.owner, "runs", rid, row)
    with pytest.raises(AgentError, match="DRAFT_CONFLICT"):
        await interaction._owned(svc, p, rid)


async def test_restart_keeps_original_preview_and_evidence(tmp_path, monkeypatch):
    cfg = settings(tmp_path)
    svc = Service(cfg)
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        rid = await interrupt(svc, p, {"message": WITH_COMMENTS})
        staged = await svc.store.get(p.owner, "creator_drafts", rid)
    finally:
        await svc.close()

    monkeypatch.setattr(interaction, "_propose", lambda *_: pytest.fail("Do not regenerate on recovery"))
    restored = Service(cfg)
    await restored.start()
    try:
        row = await settled(restored, p, rid)
        assert row["snapshot"]["status"] == "SUCCEEDED"
        assert (await interaction._owned(restored, p, rid)) == staged
        assert staged["state"] == "DRAFT" and len(staged["items"]) == 1
    finally:
        await restored.close()
