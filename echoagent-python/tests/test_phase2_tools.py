"""Exercise native and guided admission through real runs with a scripted model."""

from dataclasses import replace

import pytest
from test_native_tools import call, conditions, facts, skill
from test_native_tools import env as env


@pytest.fixture(params=[False, True], ids=["native", "guided"])
def planner(env, request):
    run, svc, _, _ = env
    svc.settings = svc.ledger.settings = replace(svc.settings, model_guided=request.param)
    return run


async def test_optional_focus_cannot_change_confirmed_video_request(planner):
    row = await planner(
        "给视频1001生成0到5秒的内容报告",
        skill("video-content"),
        call("analyze_video_content", dict(video_id=1001, start_ms=0, end_ms=5000, focus="未确认条件")),
    )
    assert row["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION"
    assert [s["tool"] for s in row["toolSpans"]] == ["read_skill"]


@pytest.mark.parametrize("adjustments", [{"playback_ms": 6000}, {"feedback_topic_id": "T1"}])
async def test_draft_items_checked_against_live_evidence_before_dispatch(planner, adjustments):
    def preview(body):
        item = dict(text="这里真有意思", playback_ms=5999)
        item.update(adjustments)
        return call(
            "prepare_danmaku_draft",
            dict(video_id=1001, video_evidence_id=facts(body)["evidence_id"], items=[item]),
        )

    row = await planner(
        "给视频1001第2秒到第6秒写一条弹幕草稿",
        skill("smart-danmaku"),
        call("analyze_video_content", dict(video_id=1001, start_ms=2000, end_ms=6000)),
        preview,
    )
    assert row["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION"
    assert [s["tool"] for s in row["toolSpans"]] == ["read_skill", "analyze_video_content"]


async def test_invalid_second_source_stops_entire_feedback_batch(env):
    run, _, _, _ = env
    row = await run(
        "给视频1001生成观众反馈报告",
        skill("audience-report"),
        [call("analyze_comments"), call("analyze_danmaku", {"video_evidence_id": "foreign"}, cid="b")],
    )
    assert row["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION"
    assert [s["tool"] for s in row["toolSpans"]] == ["read_skill"]


async def test_unrelated_original_id_on_second_page_blocks_first_page_too(env):
    run, _, _, _ = env
    report = await run(
        "给视频1001生成观众反馈报告",
        skill("audience-report"),
        call("prepare_feedback_materials"),
        lambda body: call("generate_feedback_report", {"materials_id": facts(body)["materials_id"]}),
    )
    assert report["snapshot"]["status"] == "SUCCEEDED"

    def pages(body):
        target = dict(result_id=facts(body)["evidence_id"], section="topics", limit=1)
        return [call("read_result", target), call("read_result", dict(target, original_id="C:99"), cid="b")]

    row = await run(
        "查看上次报告的第一个主题",
        skill("resource-discovery"),
        lambda body: call("read_report", conditions(body)),
        pages,
        sessionId=report["snapshot"]["sessionId"],
    )
    assert [s["tool"] for s in row["toolSpans"]] == ["read_skill", "read_report"]
    assert row["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION"


async def test_latest_valid_playback_is_offered_and_accepted(planner):
    def preview(body):
        name = "prepare_danmaku_draft"
        functions = {item["function"]["name"]: item["function"] for item in body["tools"]}
        items = functions[name]["parameters"]["properties"]["items"]
        fields = items["items"]["properties"]
        assert items["minItems"] == items["maxItems"] == 1
        assert set(fields) == {"text", "playback_ms"}
        assert (fields["playback_ms"]["minimum"], fields["playback_ms"]["maximum"]) == (2000, 5999)
        return call(
            name,
            dict(
                video_id=1001,
                video_evidence_id=facts(body)["evidence_id"],
                items=[{"text": "这一幕很精彩", "playback_ms": 5999}],
            ),
        )

    row = await planner(
        "给视频1001第2秒到第6秒写一条弹幕草稿",
        skill("smart-danmaku"),
        call("analyze_video_content", dict(video_id=1001, start_ms=2000, end_ms=6000)),
        preview,
    )
    assert row["snapshot"]["status"] == "SUCCEEDED", row["snapshot"]
    assert row["tools"] == ["read_skill", "analyze_video_content", "prepare_danmaku_draft"]
