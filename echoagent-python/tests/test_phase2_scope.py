"""Only admitted request constraints can authorize a business result."""

from dataclasses import replace
from datetime import timedelta

import pytest
from test_guard_planning_v7 import demo as demo
from test_native_tools import env as env
from test_native_tools import skill
from test_native_v3_dialog import daily

from echoagent import query, targets, workflow
from echoagent.video import chat


@pytest.mark.parametrize(
    "message,page,previous,expected,conflict",
    [
        ("视频编号为1002", None, "1001", "1002", False),
        ("视频1001和1002", None, "1001", None, True),
        ("视频ID:1002", "1001", None, None, True),
        ("视频ID:abc", "1001", "1002", None, True),
        ("分析视频2到6秒的画面", "1001", None, "1001", False),
        ("再看一下", None, "1001", "1001", False),
        ("再看一下", None, None, None, False),
    ],
)
def test_no_implicit_fallback_from_a_conflicting_target(message, page, previous, expected, conflict):
    choice = targets.resolve(message, page, fallback=previous)
    assert choice.conflict is conflict and choice.video_id == expected


def assert_rejected(row):
    assert row["snapshot"]["status"] == "FAILED"
    assert row["snapshot"]["errorCode"] == "INVALID_EVIDENCE"
    assert not row["snapshot"].get("answer") and not row["evidence"]


@pytest.mark.parametrize("wrong", ["video", "day"])
@pytest.mark.parametrize("mode", ["rule", "native"])
async def test_other_valid_metric_cannot_replace_frozen_request(env, monkeypatch, mode, wrong):
    run, svc, _, _ = env
    original = query._daily

    async def redirected(bridge, task, vid, day, *rest, **kw):
        if wrong == "video":
            vid = "1002"
        else:
            day = (task.today - timedelta(days=2)).isoformat()
        return await original(bridge, task, vid, day, *rest, **kw)

    monkeypatch.setattr(query, "_daily", redirected)
    svc.settings = svc.ledger.settings = replace(svc.settings, model_first=mode == "native")
    script = (skill("video-metrics"), daily, "完成") if mode == "native" else ()
    assert_rejected(await run("查视频1001昨天的弹幕数", *script))


async def test_other_valid_clip_cannot_replace_explicit_range(demo, monkeypatch):
    run, _, _ = demo
    original = chat.analyze

    async def other_clip(svc, p, vid, start, end, *args, **kwargs):
        return await original(svc, p, vid, start + 1000, end + 1000, *args, **kwargs)

    monkeypatch.setattr(chat, "analyze", other_clip)
    assert_rejected(await run("分析视频1001第2秒到第6秒的画面"))


async def test_feedback_must_still_match_the_pending_delivery(demo, monkeypatch):
    run, _, _ = demo
    original = workflow.operation

    async def changed(*args, **kw):
        out = await original(*args, **kw)
        out.text = "未经确认的替换内容"
        return out

    monkeypatch.setattr(workflow, "operation", changed)
    assert_rejected(await run("分析视频1001的评论"))


async def test_checkpoint_sequence_cannot_reauthorize_a_different_request(demo):
    from echoagent.contracts import AgentError
    from echoagent.feedback import workflow as audience
    from echoagent.feedback.stores import JOBS, persist

    _, svc, p = demo
    row, _ = await svc.ledger.admit(p, {"message": "分析视频1001的评论"}, None)
    rid = row["snapshot"]["runId"]
    task = await svc.prepare(p, row)
    await svc.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
    await svc.ledger.transition(p.owner, rid, "RUNNING", "WAITING_OPERATION")
    job = audience.new_job(svc, task, audience._range(task, task.message, "1001"))
    await persist(svc.store, p.owner, job)
    # This writer has the current sequence number but its nested conditions changed.
    job["request"]["sources"].append("DANMAKU")
    with pytest.raises(AgentError, match="INVALID_OPERATION_STATE"):
        await persist(svc.store, p.owner, job)
    saved = await svc.store.get(p.owner, JOBS, rid)
    assert saved["request"]["sources"] == ["COMMENT"]


@pytest.mark.parametrize(
    "meta",
    [
        {"videoId": "1001", "readable": "false"},
        {"videoId": "1001", "videoEvidence": {"videoId": "1002", "sourceVersion": "v2"}},
        {"videoEvidence": {"videoId": "1002", "sourceVersion": "v2"}},
    ],
)
async def test_inconsistent_access_metadata_fails_before_any_lookup(demo, monkeypatch, meta):
    from echoagent.contracts import AgentError

    _, svc, p = demo

    async def unexpected(*args, **kwargs):
        pytest.fail("rejected before contacting the bridge")

    monkeypatch.setattr(svc.bridge, "require", unexpected)
    with pytest.raises(AgentError, match="INVALID_EVIDENCE"):
        await svc.check_meta(p, meta)


@pytest.mark.parametrize("message", ["给视频1001生成观众反馈报告", "给视频1001生成2到6秒的视频内容报告"])
async def test_private_report_must_match_the_validated_content(tmp_path, monkeypatch, message):
    from echoagent.config import Settings
    from echoagent.service import Service

    svc = Service(Settings(artifact_dir=str(tmp_path / "private")))
    await svc.start()
    try:
        stage = svc.vault.stage

        async def swapped(owner, rid, items):
            return await stage(owner, rid, [dict(item, content="<p>其他报告</p>") for item in items])

        monkeypatch.setattr(svc.vault, "stage", swapped)
        p = await svc.bridge.principal("demo")
        rid = (await svc.create(p, {"message": message}, None))["runId"]
        await svc.inflight[rid]
        row = await svc.record(p, rid)
        assert row["snapshot"]["errorCode"] == "INVALID_ARTIFACT"
        assert not row["evidence"] and not await svc.store.get(p.owner, "artifacts", rid)
        assert await svc.store.scan("_", "object_gc")
        assert all(event["type"] != "ARTIFACT_READY" for event in row["events"])
    finally:
        await svc.close()


async def test_feedback_video_read_must_respect_the_authorized_cursor(demo, monkeypatch):
    from echoagent import video

    run, _, _ = demo
    analyze = video.analyze

    async def shifted(*args, **kwargs):
        kwargs["start_ms"] += 1000
        return await analyze(*args, **kwargs)

    monkeypatch.setattr(video, "analyze", shifted)
    assert_rejected(
        await run("给视频1001结合当前画面生成观众反馈报告", context={"videoId": "1001", "playbackMs": 42000})
    )


async def test_draft_feedback_source_is_bound_before_preview(demo, monkeypatch):
    from echoagent import feedback

    run, svc, p = demo
    prepare = feedback.prepare_for_draft

    async def other_source(svc, task, vid, request):
        request["sources"] = ["DANMAKU"]
        return await prepare(svc, task, vid, request)

    monkeypatch.setattr(feedback, "prepare_for_draft", other_source)
    row = await run("根据观众反馈为视频1001写评论草稿")
    assert_rejected(row)
    assert not await svc.store.get(p.owner, "creator_drafts", row["snapshot"]["runId"])


async def test_foreground_decision_matches_the_committed_answer(demo, monkeypatch):
    run, svc, _ = demo
    commit = svc.ledger.deliver

    async def swap(p, rid, out, *args, **kwargs):
        out.text = "查询的是另一条视频。"
        return await commit(p, rid, out, *args, **kwargs)

    monkeypatch.setattr(svc.ledger, "deliver", swap)
    assert_rejected(await run("查视频1001昨天的弹幕数"))
