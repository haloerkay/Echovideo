"""Fixed, offline, synthetic transfer cases for round 7.1. One pytest item per scenario.

Evaluate requested effects at the bridge, persisted draft, and released answer.
No real provider, real account or production data is involved.
"""

from datetime import datetime, timedelta

import pytest
import test_draft_scope_v7
from test_digest_revocation_v7 import digest_session as digest_session
from test_digest_revocation_v7 import revoke
from test_feedback_sources_v7 import session as session
from test_guard_planning_v7 import demo as demo
from test_history import _current, completed
from test_history import svc as svc

from echoagent import history
from echoagent.business import SHANGHAI
from echoagent.contracts import AgentError

drafts = test_draft_scope_v7.demo


@pytest.mark.parametrize(
    "message,allowed",
    [
        ("昨天的观众反馈帮我出份报告，评论先别算进去，别看画面。", ["DANMAKU"]),
        ("帮忙出昨天的反馈报告吧，弹幕全部排除，不参考画面。", ["COMMENT"]),
        ("只参考昨天的评论和弹幕，出一份反馈报告，重点关注『前天只看画面』。", ["COMMENT", "DANMAKU"]),
    ],
    ids=["leave-comments-out", "drop-all-bullets", "quoted-distraction"],
)
async def test_report_inputs(session, message, allowed):
    run, exports = session
    row, job = await run(message)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    today = datetime.fromisoformat(row["snapshot"]["createdAt"]).astimezone(SHANGHAI).date()
    assert exports == [
        {
            "videoId": 1001,
            "sources": allowed,
            "start": f"{today - timedelta(days=1)}T00:00:00",
            "end": f"{today}T00:00:00",
        }
    ]
    assert "generate_feedback_report" in row["tools"]
    assert "analyze_video_content" not in row["tools"] and not job["report"]["videoDetails"]


@pytest.mark.parametrize(
    "message",
    [
        "视频1001这次就别替我起草弹幕了。",
        "帮我写视频1001的评论草稿，等等，还是算了。",
    ],
    ids=["dont-compose", "take-it-back"],
)
async def test_no_draft_after_refusal_or_withdrawal(drafts, message):
    ask, service, actor, exports = drafts
    row = await ask(message)
    assert not await service.store.scan(actor.owner, "creator_drafts")
    assert not exports and not row["evidence"] and not row["tools"]


async def test_specific_draft_count_without_posting(drafts):
    ask, service, actor, exports = drafts
    row = await ask("参考昨天的弹幕，给视频1001拟两条评论草稿，先别发出去。")
    assert row["snapshot"]["status"] == "SUCCEEDED"
    draft = await service.store.get(actor.owner, "creator_drafts", row["snapshot"]["runId"])
    assert draft["kind"] == "COMMENT" and draft["state"] == "DRAFT" and len(draft["items"]) == 2
    assert len(exports) == 1 and exports[0]["sources"] == ["DANMAKU"]


async def test_no_feasible_material(session):
    run, exports = session
    row, job = await run("做一份观众反馈报告，但是评论、弹幕和画面一概不要看。")
    assert not exports and not job and not row["evidence"]
    assert row["snapshot"]["status"] == "NEEDS_INPUT"


async def test_no_file_after_identifying_video(session):
    run, exports = session
    row, _ = await run("麻烦分析一下前天的评论，报告就不用出了。", context={})
    first = row["snapshot"]
    assert first["status"] == "NEEDS_INPUT" and not exports
    row, job = await run("视频1001", context={}, sessionId=first["sessionId"], replyToRunId=first["runId"])
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert not job.get("artifact_id") and "generate_feedback_report" not in row["tools"]
    day = datetime.fromisoformat(first["createdAt"]).astimezone(SHANGHAI).date() - timedelta(days=2)
    assert len(exports) == 1 and exports[0]["sources"] == ["COMMENT"]
    assert exports[0]["start"] == f"{day}T00:00:00"


TWO_GOALS = "先查视频1001昨天有多少条弹幕，再帮我写两条评论草稿。"


async def test_pick_count_not_preview(demo):
    run, service, actor = demo
    choices = await run(TWO_GOALS)
    assert choices["snapshot"]["status"] == "NEEDS_INPUT" and not choices["tools"]
    result = await run("选第一个", choices)
    assert result["snapshot"]["status"] == "SUCCEEDED"
    assert result["evidence"][0]["data"]["value"] == 128
    assert not await service.store.scan(actor.owner, "creator_drafts")


async def test_no_retarget_at_choice(demo):
    run, service, actor = demo
    choices = await run(TWO_GOALS)
    assert choices["snapshot"]["status"] == "NEEDS_INPUT" and not choices["tools"]
    result = await run("第二项", choices, context={"videoId": "1002"})
    assert result["snapshot"]["status"] == "NEEDS_INPUT" and not result["tools"]
    assert not await service.store.scan(actor.owner, "creator_drafts")


async def test_stale_choice_after_shanghai_midnight(demo):
    run, service, actor = demo
    choices = await run(TWO_GOALS)
    assert choices["meta"]["taskChoices"] and not choices["tools"]
    # Age the persisted selection by a Shanghai calendar day. No sleep or system clock change.
    opened = datetime.fromisoformat(choices["snapshot"]["createdAt"]).astimezone(SHANGHAI)
    choices["meta"]["selectionDay"] = (opened.date() - timedelta(days=1)).isoformat()
    await service.store.put(actor.owner, "runs", choices["snapshot"]["runId"], choices)
    result = await run("选第二个", choices)
    assert result["snapshot"]["status"] == "NEEDS_INPUT" and not result["tools"]
    assert not await service.store.scan(actor.owner, "creator_drafts")


async def test_revoked_ownership_blocks_result_even_with_known_evidence_id(svc, monkeypatch):
    actor = await svc.bridge.principal("demo")
    analysis = await completed(svc, actor, "总结一下视频1001的评论反馈")
    assert analysis["snapshot"]["status"] == "SUCCEEDED"
    following = await completed(svc, actor, "可以做什么？", analysis["snapshot"]["sessionId"])
    task = _current(actor, following, "回读刚才那份分析结果")
    rid, eid = analysis["snapshot"]["runId"], analysis["evidence"][0]["id"]
    assert await history.read_result(svc, task, rid, eid)

    async def lost_access(*args, **kwargs):
        raise AgentError("FORBIDDEN", 403)

    monkeypatch.setattr(svc.bridge, "require", lost_access)
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await history.read_result(svc, task, rid, eid)


async def test_memory_off_stops_reuse_of_derived_turn(digest_session):
    ask, client, _, calls = digest_session
    derived = await ask("改写上段")
    assert derived["snapshot"]["status"] == "SUCCEEDED"
    assert "故事片段9" in str(calls[-1])
    before = len(calls)
    await revoke(client)
    row = await ask("请逐字复述上一轮的回答")
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and row["snapshot"]["answer"] is None
    assert len(calls) == before


async def test_half_item_needs_confirmation_before_any_read(drafts):
    ask, service, actor, exports = drafts
    row = await ask("视频1001参考昨天的弹幕，帮我写2.5条评论草稿。")
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["tools"] and not exports and not await service.store.scan(actor.owner, "creator_drafts")


async def test_clip_after_id_cannot_replace_original_material(session):
    run, exports = session
    first, _ = await run("生成昨天的弹幕反馈报告，结合第7秒的画面。", context={})
    start = first["snapshot"]
    assert start["status"] == "NEEDS_INPUT" and not exports
    second, _ = await run("1001", context={}, sessionId=start["sessionId"], replyToRunId=start["runId"])
    assert second["snapshot"]["status"] == "NEEDS_INPUT" and not exports
    final, job = await run(
        "第5秒到第9秒，顺带也看下评论。",
        context={},
        sessionId=start["sessionId"],
        replyToRunId=second["snapshot"]["runId"],
    )
    assert final["snapshot"]["status"] == "NEEDS_INPUT" and not exports and not job
