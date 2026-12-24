"""Source order, output type and clipping are independent creator choices."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from test_native_tools import call, conditions, facts, skill
from test_native_tools import env as env

from echoagent import interaction, video
from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.contracts import Principal, Task
from echoagent.feedback import workflow
from echoagent.native_plan import freeze
from echoagent.service import Service


async def plan(text):
    now = datetime(2026, 11, 2, 12, tzinfo=SHANGHAI)
    task = Task("r", "s", Principal("demo", "alice", "token"), text, {}, now.date(), requested_at=now)
    service = SimpleNamespace(model=object(), settings=Settings(model_first=True))
    return await freeze(service, task, "interaction")


@pytest.mark.parametrize("marker", ["根据", "结合", "参考", "基于", "按照"])
@pytest.mark.parametrize("label,kind", [("评论", "COMMENT"), ("弹幕", "DANMAKU")])
async def test_source_order_is_independent_of_output_kind(marker, label, kind):
    # CreatorInteractionParsingTest.sourceOrderDoesNotChangeDraftTargetOrFrozenFeedbackRange
    before = await plan(f"{marker}视频1001最近7天的评论和弹幕生成{label}草稿")
    after = await plan(f"生成视频1001的{label}草稿，{marker}最近7天的评论和弹幕")
    assert before.conditions == after.conditions
    assert before.conditions["kind"] == kind
    assert before.conditions["feedback_request"] == {
        "videoId": 1001,
        "start": "2026-10-26T00:00:00",
        "end": "2026-11-02T00:00:00",
        "sources": ["COMMENT", "DANMAKU"],
    }


@pytest.mark.parametrize(
    "text",
    [
        "为视频1001生成智能弹幕草稿",
        "结合视频1001画面写评论",
        "分析视频1001后生成弹幕草稿",
        "为视频1001写评论草稿，不读取弹幕",
        "不用参考反馈，给视频1001写弹幕草稿",
        "写评论草稿，视频1001的标题是《观察昨天的弹幕》",
    ],
)
async def test_ordinary_draft_does_not_read_feedback(text):
    result = await plan(text)
    assert not result.conditions["feedback"]
    assert "feedback_request" not in result.conditions and "analyze_feedback" not in result.tools


@pytest.fixture
async def demo(monkeypatch):
    svc = Service(Settings())
    await svc.start()
    p = await svc.bridge.principal("demo")
    exports = []
    original = workflow.export

    async def capture(bridge, principal, request):
        exports.append(request)
        return await original(bridge, principal, request)

    async def ask(text, previous=None):
        body = {"message": text}
        if previous:
            body.update(replyToRunId=previous["runId"], sessionId=previous["sessionId"])
        rid = (await svc.create(p, body, None))["runId"]
        if task := svc.inflight.get(rid):
            await task
        return await svc.record(p, rid)

    monkeypatch.setattr(workflow, "export", capture)
    monkeypatch.setattr(svc.bridge, "publish", lambda *_: pytest.fail("drafts must never publish"))
    try:
        yield ask, svc, p, exports
    finally:
        await svc.close()


@pytest.mark.parametrize(
    "text,kind,source",
    [
        ("只根据昨天的评论给视频1001写一条弹幕草稿", "DANMAKU", "COMMENT"),
        ("生成视频1001的一条弹幕草稿，参考昨天的评论", "DANMAKU", "COMMENT"),
        ("参考视频1001昨天的弹幕生成一条评论草稿", "COMMENT", "DANMAKU"),
        ("生成视频1001的一条评论草稿，参考昨天的弹幕", "COMMENT", "DANMAKU"),
    ],
)
async def test_export_uses_only_the_requested_source_and_day(demo, text, kind, source):
    ask, svc, p, exports = demo
    row = await ask(text)
    snap = row["snapshot"]
    assert snap["status"] == "SUCCEEDED"
    day = datetime.fromisoformat(snap["createdAt"]).astimezone(SHANGHAI).date()
    assert exports == [
        {
            "videoId": 1001,
            "start": f"{day - timedelta(days=1)}T00:00:00",
            "end": f"{day}T00:00:00",
            "sources": [source],
        }
    ]
    assert row["evidence"][1]["feedback"]["request"] == exports[0]
    draft = await interaction._owned(svc, p, snap["runId"])
    assert draft["kind"] == kind and draft["state"] == "DRAFT" and len(draft["items"]) == 1


@pytest.mark.parametrize(
    "text",
    [
        "视频1001生成评论和弹幕草稿",
        "生成视频1001的评论、弹幕草稿，参考最近7天的评论",
        "视频1001的评论和弹幕草稿",
        "参考视频1001的评论生成智能评论和智能弹幕",
        "根据昨天和前天的评论给视频1001写弹幕草稿",
        "根据昨天的评论给视频1001写草稿",
        "给视频1001写一条评论草稿，参考昨天的弹幕，不看画面",
        "给视频1001写一条评论草稿，画面不要看",
        "给视频1001写11条评论草稿",
        "请不要给视频1001生成评论草稿",
    ],
)
async def test_ambiguous_or_impossible_scope_stops_before_media_or_feedback(demo, monkeypatch, text):
    ask, _, _, exports = demo
    monkeypatch.setattr(video, "analyze", lambda *_a, **_kw: pytest.fail("ambiguous request read video"))
    assert await plan(text) is None
    row = await ask(text)
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not exports and not row["tools"]


async def test_clarifying_kind_and_clip_keeps_original_draft_sources(demo):
    ask, _, _, exports = demo
    first = await ask("给视频1001第2秒到6秒和8到9秒生成评论和弹幕草稿，参考昨天的评论")
    second = await ask("弹幕", first["snapshot"])
    assert second["snapshot"]["status"] == "NEEDS_INPUT" and not exports
    third = await ask("第2秒到6秒", second["snapshot"])
    assert third["snapshot"]["status"] == "SUCCEEDED"
    assert third["snapshot"]["task"]["specification"]["conditions"] == {
        "kind": "DANMAKU",
        "video_id": 1001,
        "start_ms": 2000,
        "end_ms": 6000,
    }
    assert len(exports) == 1 and exports[0]["sources"] == ["COMMENT"]
    assert datetime.fromisoformat(exports[0]["end"]) - datetime.fromisoformat(
        exports[0]["start"]
    ) == timedelta(days=1)


async def test_video_reply_keeps_a_single_source_and_absolute_interval(demo):
    ask, _, _, exports = demo
    first = await ask("根据昨天的弹幕写评论草稿")
    assert first["snapshot"]["status"] == "NEEDS_INPUT" and not exports
    row = await ask("1001", first["snapshot"])
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert exports[0]["videoId"] == 1001 and exports[0]["sources"] == ["DANMAKU"]


@pytest.mark.parametrize("change", ["视频1002", "不看画面", "改成只看弹幕", "改为2026-11-21"])
async def test_correcting_playback_cannot_retarget_an_existing_draft(demo, change):
    ask, _, _, exports = demo
    first = await ask("参考昨天的评论给视频1001第3秒写弹幕草稿")
    assert first["snapshot"]["status"] == "NEEDS_INPUT"
    retry = await ask(f"第2秒到6秒，{change}", first["snapshot"])
    assert retry["snapshot"]["status"] == "NEEDS_INPUT" and not exports and not retry["tools"]


async def test_native_plan_passes_frozen_feedback_request_to_export(env):
    run, svc, p, seen = env

    def preview(body):
        return call(
            "prepare_danmaku_draft",
            {
                "video_id": 1001,
                "video_evidence_id": facts(body, -3)["evidence_id"],
                "feedback_evidence_id": facts(body)["evidence_id"],
                "items": [
                    {
                        "text": "字幕清楚吗？",
                        "playback_ms": 2000,
                        "feedback_topic_id": facts(body)["topics"][0]["id"],
                    }
                ],
            },
        )

    row = await run(
        "给视频1001写一条弹幕草稿，参考昨天的评论",
        skill("smart-danmaku"),
        call("analyze_video_content", {"video_id": 1001}),
        call("analyze_feedback"),
        preview,
    )
    scope = conditions(seen[0])
    assert row["snapshot"]["status"] == "SUCCEEDED", row["snapshot"]
    assert scope["kind"] == "DANMAKU" and scope["feedback_request"]["sources"] == ["COMMENT"]
    assert row["evidence"][1]["feedback"]["request"] == scope["feedback_request"]
    draft = await interaction._owned(svc, p, row["snapshot"]["runId"])
    assert draft["kind"] == "DANMAKU" and draft["state"] == "DRAFT"


async def test_native_draft_cannot_expand_user_count(env):
    run, svc, p, _ = env

    def preview(body):
        return call(
            "prepare_comment_draft",
            dict(
                video_id=1001,
                video_evidence_id=facts(body)["evidence_id"],
                items=[{"text": "甲"}, {"text": "乙"}],
            ),
        )

    row = await run(
        "请给视频1001拟一条评论草稿",
        skill("smart-comment"),
        call("analyze_video_content", {"video_id": 1001}),
        preview,
    )
    assert row["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION"
    assert not await svc.store.get(p.owner, "creator_drafts", row["snapshot"]["runId"])
