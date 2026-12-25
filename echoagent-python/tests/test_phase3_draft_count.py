"""Freeze the number of outputs independently of video IDs and input feedback."""

import pytest
from test_draft_scope_v7 import demo as demo
from test_draft_scope_v7 import plan
from test_guided_v8 import guided as guided
from test_guided_v8 import propose, step
from test_native_tools import call, conditions, facts, skill
from test_native_tools import env as env

from echoagent import interaction, video

REVIEW = "先给我拟两条视频1002的评论草稿，我自己挑，先别发。"


async def test_review_copy_creates_exactly_two_unsent_comments(demo):
    ask, svc, principal, exports = demo
    row = await ask(REVIEW)
    assert row["snapshot"]["status"] == "SUCCEEDED" and not exports
    draft = await interaction._owned(svc, principal, row["snapshot"]["runId"])
    assert draft["kind"] == "COMMENT" and draft["videoId"] == "1002"
    assert len(draft["items"]) == 2
    assert draft["state"] == "DRAFT" and not draft["confirmed"] and not draft["receipt"]


@pytest.mark.parametrize(
    "message,count,kind",
    [
        (REVIEW, 2, "COMMENT"),
        ("写 1 条 视频编号为 1002 的弹幕草稿", 1, "DANMAKU"),
        ("起草十条视频ID：1002的智能评论草稿", 10, "COMMENT"),
        ("生成2条视频1002弹幕草稿", 2, "DANMAKU"),
    ],
)
async def test_model_plan_binds_count_across_target_only(message, count, kind):
    assert (await plan(message)).conditions == {
        "video_id": 1002,
        "kind": kind,
        "item_count": count,
        "feedback": False,
    }


async def test_guided_tool_constrains_the_actual_suggestion_array(guided, monkeypatch):
    run, svc, principal, seen = guided
    monkeypatch.setattr(svc.bridge, "publish", lambda *_: pytest.fail("must stop at preview"))

    def preview(body):
        name, args = step(body)
        return call(name, {**args, "items": [{"text": "想听幕后故事吗？"}, {"text": "喜欢哪个细节？"}]})

    row = await run(REVIEW, propose, propose, preview)
    [tool] = [t["function"] for t in seen[-1]["tools"] if t["function"]["name"] == "prepare_comment_draft"]
    items = tool["parameters"]["properties"]["items"]
    assert items["minItems"] == items["maxItems"] == 2
    assert row["snapshot"]["status"] == "SUCCEEDED"
    draft = await interaction._owned(svc, principal, row["snapshot"]["runId"])
    assert len(draft["items"]) == 2 and draft["state"] == "DRAFT"


async def test_native_tool_cannot_substitute_the_default_three(env):
    run, svc, principal, seen = env

    def too_many(body):
        return call(
            "prepare_comment_draft",
            {
                "video_id": 1002,
                "video_evidence_id": facts(body)["evidence_id"],
                "items": [{"text": text} for text in ("甲", "乙", "丙")],
            },
        )

    row = await run(
        REVIEW, skill("smart-comment"), call("analyze_video_content", {"video_id": 1002}), too_many
    )
    assert conditions(seen[0])["item_count"] == 2
    assert row["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION"
    assert not await svc.store.scan(principal.owner, "creator_drafts")


@pytest.mark.parametrize("amount", ["零", "十一", "1.5", "- 2", "1 至 2", "两条或三"])
async def test_invalid_or_ambiguous_amount_stops_before_media(demo, monkeypatch, amount):
    ask, svc, principal, exports = demo
    monkeypatch.setattr(video, "analyze", lambda *_a, **_kw: pytest.fail("must clarify before media"))
    message = f"给我拟{amount}条视频1002的评论草稿"
    assert await plan(message) is None
    row = await ask(message)
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not row["tools"]
    assert not exports and not await svc.store.scan(principal.owner, "creator_drafts")


@pytest.mark.parametrize(
    "message",
    ["写两条视频1002的评论草稿，三条", "写两条视频1002的三条评论草稿", "写视频1002的评论草稿一条或两条"],
)
async def test_conflicting_suffix_cannot_override_prefix(message):
    assert await plan(message) is None


async def test_input_feedback_count_cannot_supply_output_count():
    result = (await plan("参考视频1002昨天的两条评论，写弹幕草稿")).conditions
    assert result["feedback_request"]["sources"] == ["COMMENT"]
    assert "item_count" not in result
    result = (await plan("参考昨天两条评论，写一条视频1002的弹幕草稿")).conditions
    assert result["feedback_request"]["sources"] == ["COMMENT"]
    assert result["item_count"] == 1
