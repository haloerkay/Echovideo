"""Integration and fault injection for bounded sequences through the real ledger."""

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest
from test_autonomous_v1 import config, run
from test_autonomous_v2 import agent as agent_fixture
from test_autonomous_v2 import fake as fake_fixture
from test_autonomous_v2 import opened
from test_checkpoints_v6 import interrupt, settled
from test_plan_proposal import payload

from echoagent import compound, interaction, model, query
from echoagent.contracts import AgentError
from echoagent.task_view import AUTONOMOUS_VERSION

agent, fake = agent_fixture, fake_fixture
CATALOG = "先查我的视频标题包含“小鸭”，再查它昨天的弹幕数"
TITLE = "先按标题查我的视频“小鸭日常 · 第二集”，再取它昨天的弹幕数。"
METRIC = "先查视频1001昨天的弹幕数"
CLIP = "看第2秒到第6秒的画面"
REPORT = "生成前天的纯评论反馈报告"
PREVIEW = "在这段拟两条弹幕草稿，只预览"
CHAIN = METRIC + "，然后" + CLIP + "，再" + PREVIEW
THREE = ("metric", "video", "draft")


def calls(agent):
    return [name for name, _ in agent[2].calls if name != "read_skill"]


async def sequence(agent, message, *actions):
    agent[2].plan = payload(*actions)
    return await run(agent, message)


def success(row, *actions):
    snap = row["snapshot"]
    assert snap["status"] == "SUCCEEDED", (
        snap.get("errorCode"),
        snap.get("clarification"),
        row.get("planning"),
    )
    assert (
        snap["executionPolicy"]["semanticsVersion"]
        == AUTONOMOUS_VERSION
        == "echovideo-python-v9-autonomous-v3"
    )
    assert row["planning"]["mode"] == "autonomous" and snap["preparationCalls"] == 1
    assert row["meta"]["compound"]["completed"] == row["compound"]["completed"] == list(actions)
    assert len(row["compound"]["seals"]) == len(actions)
    assert row["compound"]["meter"] == [snap["totalModelCalls"], row["usage"]]
    ids = [item["id"] for item in row["evidence"]]
    assert len(set(ids)) == len(ids) and ids == snap["answer"]["evidenceIds"]
    assert all(f["runId"] == snap["runId"] for f in row["evidence"])


@pytest.mark.parametrize("days", ["昨天", "前天和昨天分别"])
async def test_catalog_only_then_one_or_two_dates(agent, days):
    row = await sequence(agent, TITLE.replace("昨天", days), "catalog", "metric")
    success(row, "catalog", "metric")
    n = 1 if days == "昨天" else 2
    assert calls(agent) == ["search_my_videos"] + ["query_video_metrics"] * n
    assert row["meta"]["videoId"] == "1002"
    assert all(r["data"]["videoId"] == 1002 for r in row["evidence"])


@pytest.mark.parametrize("count,more", [(0, False), (1, True), (2, False), (2, True)])
async def test_no_guess_even_when_page_truncated(agent, monkeypatch, count, more):
    svc, _, _ = agent
    items = [dict(videoId=str(1001 + i), title="小鸭 第" + str(i) + "集") for i in range(count)]
    lookup = AsyncMock(return_value=dict(items=items, nextOffset=count, hasMore=more))
    monkeypatch.setattr(svc.bridge, "search", lookup)
    row = await sequence(agent, CATALOG, "catalog", "metric")
    assert calls(agent) == ["search_my_videos"]
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not row["evidence"]
    assert row["compound"]["completed"] == ["catalog"]
    hint = row["snapshot"]["clarification"]
    assert "唯一" in hint and all(item["videoId"] in hint for item in items)
    assert lookup.await_count == 1


@pytest.mark.parametrize(
    "fault,expected",
    [
        ("foreign", "FORBIDDEN"),
        ("revoked", "FORBIDDEN"),
        ("title", "INVALID_EVIDENCE"),
        ("offset", "INVALID_EVIDENCE"),
    ],
)
async def test_catalog_requires_owned_matching_complete_result(agent, monkeypatch, fault, expected):
    svc, _, _ = agent
    item = dict(
        videoId="2001" if fault == "foreign" else "1002", title="无关结果" if fault == "title" else "小鸭"
    )
    monkeypatch.setattr(
        svc.bridge,
        "search",
        AsyncMock(return_value=dict(items=[item], nextOffset=7 if fault == "offset" else 1, hasMore=False)),
    )
    if fault == "revoked":
        seen = 0

        async def revoke(*args, **kwargs):
            nonlocal seen
            seen += 1
            if seen > 1:
                raise AgentError("FORBIDDEN", 403)

        monkeypatch.setattr(svc.bridge, "require", revoke)
    row = await sequence(agent, CATALOG, "catalog", "metric")
    assert row["snapshot"]["errorCode"] == expected and not row["evidence"]
    assert calls(agent) == ["search_my_videos"]


async def test_three_steps_reuse_only_frozen_clip_and_preview(agent):
    svc, p, fake = agent
    row = await sequence(agent, CHAIN, *THREE)
    success(row, *THREE)
    assert calls(agent) == ["query_video_metrics", "analyze_video_content", "prepare_danmaku_draft"]
    assert len(fake.prompts) == 1 and not any("publish" in name for name in fake.offered)
    metric, clip = row["evidence"]
    assert "data" in metric and "videoContent" in clip
    rid = row["snapshot"]["runId"]
    preview = await svc.store.get(p.owner, "creator_drafts", rid)
    assert preview["state"] == "DRAFT" and preview["confirmed"] is None
    assert preview["basis"]["videoEvidenceId"] == clip["id"]
    assert preview["basis"]["feedbackEvidenceId"] is None and len(preview["items"]) == 2
    assert all(2000 <= x["playbackMs"] < 6000 for x in preview["items"])
    interaction._verify(preview, row, True)
    preview["basis"]["videoEvidenceId"] = metric["id"]
    with pytest.raises(ValueError):
        interaction._verify(preview, row, True)


@pytest.mark.parametrize("reverse", [False, True])
async def test_waiting_boundary_preserves_one_operation_and_shared_meter(agent, reverse):
    svc, p, _ = agent
    text = "视频1001先" + REPORT + "，再给出昨天的弹幕数" if reverse else METRIC + "，再" + REPORT
    actions = ("report", "metric") if reverse else ("metric", "report")
    row = await sequence(agent, text, *actions)
    success(row, *actions)
    rid = row["snapshot"]["runId"]
    job = await svc.store.get(p.owner, "feedback_jobs", rid)
    assert job["phase"] == "READY" and not await svc.store.get(p.owner, "pending_delivery", rid)
    assert job["evidence_id"] == row["evidence"][0 if reverse else 1]["id"]
    assert (row["compound"]["operationMeter"][0] < row["compound"]["meter"][0]) is reverse
    assert len((await svc.store.get(p.owner, "artifacts", rid))["items"]) == 1


@pytest.mark.parametrize(
    "bad",
    [
        "count",
        "order",
        "dependency",
        "truncated",
        "extra",
        "target",
        "missing",
        "four",
        "unselected",
        "history",
        "quoted",
        "wrong_filter",
    ],
)
async def test_no_partial_execution_of_invalid_proposal(agent, bad):
    svc, p, fake = agent
    fake.plan = payload(*THREE)
    text = CHAIN
    if bad == "count":
        fake.plan["steps"][-1]["count"] = 3
    elif bad == "order":
        fake.plan = payload("video", "metric", "draft")
    elif bad == "dependency":
        fake.plan["steps"][-1]["depends_on"] = ["s1"]
    elif bad == "truncated":
        fake.plan = payload("metric", "video")
    elif bad == "extra":
        text = METRIC + "，接着" + CLIP
    elif bad == "target":
        text = text.replace("再在", "再在视频1002")
    elif bad == "missing":
        text = text.replace("昨天", "")
    elif bad == "four":
        text += "，再查前天的弹幕数"
        fake.plan = payload(*THREE, "metric")
    elif bad == "unselected":
        text = METRIC + "，再写两条弹幕草稿"
        fake.plan = payload("metric", "draft")
    elif bad == "history":
        fake.plan = payload("history", "video", "draft")
    elif bad == "quoted":
        text = "“" + text + "”"
    else:
        text = "先查我的视频标题包含“小鸭”第2页，再查它昨天的弹幕数"
        fake.plan = payload("catalog", "metric")
    row = await run(agent, text)
    assert row["snapshot"]["status"] in {"NEEDS_INPUT", "FAILED"}
    assert not row["evidence"] and not row.get("toolSpans")
    assert not await svc.store.scan(p.owner, "feedback_jobs")
    assert not await svc.store.scan(p.owner, "creator_drafts")


@pytest.mark.parametrize(
    "fault,code",
    [
        ("cancel", None),
        ("permission", "FORBIDDEN"),
        ("lost", "OPERATION_RESULT_UNKNOWN"),
        ("timeout", "DEADLINE_EXCEEDED"),
        ("exhausted", "MODEL_CALL_BUDGET_EXCEEDED"),
        ("tokens", "MODEL_TOKEN_BUDGET_EXCEEDED"),
        ("auth", "AUTH_CONTEXT_EXPIRED"),
    ],
)
async def test_second_step_failure_stops_all_later_dispatch(agent, monkeypatch, fault, code):
    from echoagent import video

    svc, p, _ = agent
    original = compound.Sequence._record

    async def between(self, service, item=None):
        await original(self, service, item)
        if len(self.results) != 1:
            return
        if fault == "cancel":
            await svc.ledger.stop(p.owner, self.task.run_id, cancel=True)
        elif fault == "permission":
            monkeypatch.setattr(svc.bridge, "require", AsyncMock(side_effect=AgentError("FORBIDDEN", 403)))
        elif fault == "exhausted":
            monkeypatch.setattr(model, "MAX_CALLS", model.usage.get().calls)
        elif fault == "tokens":
            monkeypatch.setattr(model, "TOKEN_LIMIT", model.usage.get().tokens)
        elif fault == "timeout":
            monkeypatch.setattr(video, "analyze", AsyncMock(side_effect=TimeoutError()))
        else:
            monkeypatch.setattr(video, "analyze", AsyncMock(side_effect=AgentError(code)))

    monkeypatch.setattr(compound.Sequence, "_record", between)
    row = await sequence(agent, CHAIN, *THREE)
    assert row["snapshot"]["status"] == ("CANCELLED" if fault == "cancel" else "FAILED")
    assert row["snapshot"]["errorCode"] == code
    assert row["compound"]["completed"] == ["metric"]
    assert row["compound"]["reason"] == (code or "USER_CANCELLED")
    assert not row["evidence"] and not row["snapshot"].get("answer")
    assert calls(agent) == ["query_video_metrics"] + (
        ["analyze_video_content"] if fault in {"lost", "timeout", "auth"} else []
    )
    for name in ("artifacts", "creator_drafts", "feedback_jobs"):
        assert not await svc.store.scan(p.owner, name)


@pytest.mark.parametrize("stage", ["query", "handoff", "meter", "swap", "answer"])
async def test_bad_metric_cannot_start_job_or_corrupt_combined_delivery(agent, monkeypatch, stage):
    svc, p, _ = agent
    if stage == "query":
        original = query._daily

        async def damage(*args):
            item = await original(*args)
            item.evidence[0]["data"]["date"] = "2001-01-01"
            return item

        monkeypatch.setattr(query, "_daily", damage)
    else:
        deliver = svc.ledger.deliver

        async def change(owner, rid, out, calls, tokens, *args):
            altered = deepcopy(out)
            if stage == "handoff":
                await svc.ledger.update_active(p.owner, rid, lambda row: row.update(deliveryHash="changed"))
            elif stage == "meter":
                calls += 1
            elif stage == "swap":
                altered.evidence.reverse()
            else:
                altered.text = altered.text.replace("弹幕", "评论")
            return await deliver(owner, rid, altered, calls, tokens, *args)

        monkeypatch.setattr(svc.ledger, "deliver", change)
    row = await sequence(agent, METRIC + "，再" + REPORT, "metric", "report")
    assert row["snapshot"]["errorCode"] == "INVALID_EVIDENCE"
    assert not row["evidence"] and not await svc.store.scan(p.owner, "artifacts")
    if stage == "query":
        assert not row["compound"]["completed"]
        assert calls(agent) == ["query_video_metrics"]
        assert not await svc.store.scan(p.owner, "feedback_jobs")


async def test_report_then_revocation_never_runs_later_query(agent, monkeypatch):
    svc, p, _ = agent
    original = compound.Sequence._record

    async def revoke(self, service, item=None):
        await original(self, service, item)
        if self.results:
            monkeypatch.setattr(svc.bridge, "require", AsyncMock(side_effect=AgentError("FORBIDDEN", 403)))

    monkeypatch.setattr(compound.Sequence, "_record", revoke)
    row = await sequence(agent, "视频1001先" + REPORT + "，再查昨天的弹幕数", "report", "metric")
    assert row["snapshot"]["errorCode"] == "FORBIDDEN"
    assert row["compound"]["completed"] == ["report"]
    assert "query_video_metrics" not in calls(agent)
    assert not row["evidence"] and not await svc.store.scan(p.owner, "artifacts")
    assert not await svc.store.scan(p.owner, "pending_delivery")


@pytest.mark.parametrize("wait", [False, True])
async def test_crash_never_replays_a_step_or_delivers_a_prefix(tmp_path, fake, wait):
    conf = config(database=f"sqlite+aiosqlite:///{tmp_path}/crash.db")
    async with opened(fake, conf) as actors:
        svc, p, _ = actors
        if wait:
            fake.plan = payload("report", "metric")

            async def stop(*args, **kwargs):
                raise asyncio.CancelledError

            svc._waiting = stop
            rid = (await svc.create(p, dict(message="视频1001先" + REPORT + "，再查昨天的弹幕数"), None))[
                "runId"
            ]
            with pytest.raises(asyncio.CancelledError):
                await svc.inflight[rid]
        else:
            fake.plan = payload(*THREE)
            rid = await interrupt(svc, p, dict(message=CHAIN))
        before = len(fake.calls)
    async with opened(fake, conf) as (svc, p, _):
        row = await settled(svc, p, rid)
        if wait:
            assert row["snapshot"]["errorCode"] == "OPERATION_RESULT_UNKNOWN"
            assert not row["evidence"] and not before
        else:
            success(row, *THREE)
        assert len(fake.calls) == before and len(fake.prompts) == 1


@pytest.mark.parametrize(
    "qualifier",
    [
        "先问我选哪一个",
        "两项中只选一项，先让我选",
        "暂时不要执行",
        "只做第一项",
        "两者任选其一",
        "等我确认后再执行",
    ],
)
async def test_reserving_a_choice_blocks_even_a_valid_order(agent, qualifier):
    row = await sequence(agent, METRIC + "，然后" + CLIP + "。" + qualifier, "metric", "video")
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not calls(agent)


@pytest.mark.parametrize(
    "message",
    [
        METRIC + "，然后分析另一条视频第2秒到第5秒的画面",
        "仅文字，" + METRIC + "，然后" + CLIP,
        "不看画面，" + METRIC + "，然后" + CLIP,
        "不看弹幕，" + METRIC + "，然后" + CLIP,
    ],
)
async def test_global_exclusion_or_new_subject_blocks_entire_sequence(agent, message):
    row = await sequence(agent, message, "metric", "video")
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not calls(agent)


@pytest.mark.parametrize("code", ["BUSINESS_TIMEOUT", "TOOL_CALL_TIMEOUT", "TOOL_TEMPORARY_ERROR"])
async def test_stop_on_first_read_timeout(agent, monkeypatch, code):
    daily = AsyncMock(side_effect=AgentError(code))
    monkeypatch.setattr(query, "_daily", daily)
    row = await sequence(agent, CHAIN, *THREE)
    assert row["snapshot"]["errorCode"] == code and daily.await_count == 1
    assert calls(agent) == ["query_video_metrics"]


async def test_report_then_missing_live_condition_is_not_a_partial_delivery(agent, monkeypatch):
    from echoagent import native_plan

    svc, p, _ = agent
    monkeypatch.setattr(native_plan, "bind_read", AsyncMock(return_value=query.clarify("请确认日期")))
    row = await sequence(agent, "视频1001先" + REPORT + "，再查昨天的弹幕数", "report", "metric")
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert row["compound"]["completed"] == ["report"]
    assert not row["snapshot"].get("answer") and not row["evidence"]
    assert not await svc.store.scan(p.owner, "artifacts")


async def test_revoke_owner_while_planning_public_clip(agent, monkeypatch):
    from echoagent import video

    svc, _, _ = agent
    media = AsyncMock(side_effect=AssertionError("must not read media"))
    monkeypatch.setattr(video, "analyze", media)

    async def check(p, vid, readable=False):
        if not readable and "analyze_video_content" in calls(agent):
            raise AgentError("FORBIDDEN", 403)

    monkeypatch.setattr(svc.bridge, "require", check)
    row = await sequence(
        agent, "先查我的视频标题包含“第二集”，再为它生成第2秒至第6秒的视频内容报告", "catalog", "video_report"
    )
    assert row["snapshot"]["errorCode"] == "FORBIDDEN"
    assert row["compound"]["completed"] == ["catalog"]
    assert "analyze_video_content" in calls(agent)
    media.assert_not_awaited()


async def test_feedback_topic_and_frame_are_separate_from_numbers(agent):
    svc, p, _ = agent
    row = await sequence(
        agent, METRIC + "，然后根据第2秒至第6秒画面和昨天的评论反馈拟两条弹幕草稿，仅预览", "metric", "draft"
    )
    success(row, "metric", "draft")
    number, clip, feedback = row["evidence"]
    preview = await svc.store.get(p.owner, "creator_drafts", row["snapshot"]["runId"])
    assert preview["basis"]["videoEvidenceId"] == clip["id"] != number["id"]
    assert preview["basis"]["feedbackEvidenceId"] == feedback["id"] != number["id"]
    topics = {topic["id"] for topic in feedback["feedback"]["topics"]}
    assert set(preview["basis"]["itemTopics"].values()) <= topics and topics

    for invalid in ([False], [0], [1, 1], [-1, 2], [1, 4], [], [1], [2, 1]):
        altered = deepcopy(row)
        altered["meta"]["compound"]["parts"][-1]["indices"] = invalid
        with pytest.raises(ValueError):
            interaction._verify(preview, altered, True)


async def test_corrupt_job_is_rejected_before_dispatching_next_read(agent, monkeypatch):
    from echoagent import workflow

    original = workflow.operation

    async def corrupt(ctx):
        result = await original(ctx)
        await ctx.svc.ledger.update_active(
            ctx.task.principal.owner, ctx.task.run_id, lambda row: row.update(deliveryHash="mismatch")
        )
        return result

    monkeypatch.setattr(workflow, "operation", corrupt)
    row = await sequence(agent, "视频1001先" + REPORT + "，再查昨天的弹幕数", "report", "metric")
    assert row["snapshot"]["errorCode"] == "INVALID_EVIDENCE"
    assert row["compound"]["completed"] == [] and "query_video_metrics" not in calls(agent)
