"""Observe intent boundaries at actual export, media and draft creation."""

from datetime import datetime, timedelta

import pytest
from test_draft_scope_v7 import demo as demo
from test_draft_scope_v7 import plan
from test_feedback_sources_v7 import session as session

from echoagent import interaction
from echoagent.business import SHANGHAI
from echoagent.feedback import scope


@pytest.mark.parametrize(
    "limit", ["不含弹幕", "弹幕除外", "不要看最近7天的弹幕", "不要根据弹幕", "排除所有弹幕", "全部弹幕除外"]
)
async def test_negative_source_does_not_select_it_or_change_window(session, limit):
    run, exports = session
    row, job = await run("给视频1001出观众反馈报告，" + limit)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert exports == [job["request"]]
    request = exports[0]
    assert request["sources"] == ["COMMENT"]
    end = (
        datetime.fromisoformat(row["snapshot"]["createdAt"])
        .astimezone(SHANGHAI)
        .replace(tzinfo=None, microsecond=0)
    )
    assert request["start"] == (end - timedelta(days=7)).isoformat()
    assert request["end"] == end.isoformat()


@pytest.mark.parametrize("quoted", ["'昨天只看评论'", '"昨天只看评论"', "‘昨天只看评论’", "「昨天只看评论」"])
async def test_quoted_focus_is_not_a_scope_filter(session, quoted):
    run, exports = session
    msg = "生成视频1001的观众反馈报告，重点关注" + quoted
    row, _ = await run(msg)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert exports[0]["sources"] == ["COMMENT", "DANMAKU"]
    assert datetime.fromisoformat(exports[0]["end"]) - datetime.fromisoformat(
        exports[0]["start"]
    ) == timedelta(days=7)
    assert scope.restore_quotes(msg, scope.unquoted(msg, "~"), "~") == msg


@pytest.mark.parametrize(
    "text",
    [
        "给视频1001写10001条评论草稿",
        "给视频1001写-2条评论草稿",
        "给视频1001写1.5条评论草稿",
        "给视频1001生成一条评论以及两条弹幕",
        "给视频1001生成评论草稿-1条",
        "给视频1001生成两条评论草稿一条",
        "给视频1001生成1至2条评论草稿",
        "给视频1001生成1 至 2 条评论草稿",
        "给视频1001生成- 2 条评论草稿",
        "给视频1001生成一条评论草稿，2条弹幕",
        "给视频1001生成弹幕草稿，10001条",
    ],
)
async def test_invalid_amount_or_kind_is_not_truncated_or_executed(demo, text):
    ask, svc, p, exports = demo
    assert await plan(text) is None
    row = await ask(text)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["tools"] and not exports and not await svc.store.scan(p.owner, "creator_drafts")


async def test_count_after_kind_and_negative_source(demo):
    ask, svc, p, exports = demo
    text = "给视频1001写弹幕草稿一条，不要根据评论"
    assert (await plan(text)).conditions == {
        "video_id": 1001,
        "feedback": False,
        "kind": "DANMAKU",
        "item_count": 1,
    }
    row = await ask(text)
    assert not exports and row["snapshot"]["status"] == "SUCCEEDED"
    draft = await interaction._owned(svc, p, row["snapshot"]["runId"])
    assert draft["kind"] == "DANMAKU" and len(draft["items"]) == 1 and draft["state"] == "DRAFT"


async def test_hour_bound_for_comments_and_draft(demo):
    ask, _, _, exports = demo
    text = "给视频1001写一条弹幕草稿，参考昨天8点的评论"
    row = await ask(text)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    for request in (exports[0], (await plan(text)).conditions["feedback_request"]):
        assert request["sources"] == ["COMMENT"]
        assert request["start"].endswith("T08:00:00") and request["end"].endswith("T09:00:00")


async def test_no_footage_versus_visual_question(session):
    run, exports = session
    row, job = await run("视频1001反馈报告，不要看画面，顺便告诉我片尾长啥样")
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not exports and not job


MIXED = "查视频1001昨天的弹幕数，然后生成昨天的评论反馈报告，结合第3秒的画面"


async def reply(run, row, message, **options):
    snap = row["snapshot"]
    assert snap["status"] == "NEEDS_INPUT"
    return await run(message, sessionId=snap["sessionId"], replyToRunId=snap["runId"], **options)


@pytest.mark.parametrize("page", [{}, {"videoId": "1001"}])
async def test_second_clarification_preserves_bound_material_and_report(session, page):
    run, exports = session
    first, _ = await run(MIXED, context={})
    second, _ = await reply(run, first, "第二项", context={})
    assert "画面区间" in second["snapshot"]["clarification"] and not exports
    final, job = await reply(run, second, "第2秒到6秒", context=page)
    assert final["snapshot"]["status"] == "SUCCEEDED"
    day = datetime.fromisoformat(first["snapshot"]["createdAt"]).astimezone(SHANGHAI).date()
    assert exports == [
        {
            "videoId": 1001,
            "start": f"{day - timedelta(days=1)}T00:00:00",
            "end": f"{day}T00:00:00",
            "sources": ["COMMENT"],
        }
    ]
    assert job["video_interval"] == [2000, 6000]
    assert job["report"]["videoDetails"]["startMs"] == 2000
    assert "generate_feedback_report" in final["tools"]


@pytest.mark.parametrize(
    "change",
    [
        "视频1002",
        "也要弹幕",
        "排除评论",
        "改成前天",
        "最近一周",
        "不要看画面",
        "不要报告",
        "只看评论，不要视频",
    ],
)
async def test_clip_only_reply_cannot_modify_other_dimensions(session, change):
    run, exports = session
    first, _ = await run(MIXED, context={})
    second, _ = await reply(run, first, "第二项", context={})
    final, job = await reply(run, second, "第2秒到6秒，" + change, context={})
    assert final["snapshot"]["status"] == "NEEDS_INPUT" and not exports and not job


@pytest.mark.parametrize("change", ["改成3条", "不要看画面", "明天", "新标题"])
async def test_draft_correction_only_accepts_playback(demo, change):
    ask, _, _, exports = demo
    first = await ask("参考昨天的评论给视频1001第3秒写弹幕草稿")
    assert first["snapshot"]["status"] == "NEEDS_INPUT"
    row = await ask(f"第2秒到6秒，{change}", first["snapshot"])
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not exports


@pytest.mark.parametrize("when", ["昨天8点半", "昨天8点到9点", "昨天8点15分"])
async def test_unsupported_hour_is_not_widened(when):
    assert await plan(f"给视频1001写一条弹幕草稿，参考{when}的评论") is None


async def test_missing_id_then_missing_clip_keeps_source(session):
    run, exports = session
    first, _ = await run("生成昨天的评论反馈报告，结合第3秒的画面", context={})
    second, _ = await reply(run, first, "1001", context={})
    final, job = await reply(run, second, "第2秒到6秒", context={})
    assert final["snapshot"]["status"] == "SUCCEEDED" and len(exports) == 1
    assert exports[0]["sources"] == ["COMMENT"] and exports[0]["videoId"] == 1001
    assert job["video_interval"] == [2000, 6000] and "generate_feedback_report" in final["tools"]


@pytest.mark.parametrize("prefix", ["分别分析", "特别参考", "区别看", "识别查看"])
def test_non_negative_bie_does_not_deny_sources(prefix):
    selected = scope.parse("视频1001" + prefix + "评论和弹幕")
    assert selected.sources == ("COMMENT", "DANMAKU")
    assert not selected.conflict and not selected.excluded
