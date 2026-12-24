"""Check source limits at extraction, export, video observation and consent renewal."""

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from echoagent.config import Settings
from echoagent.contracts import Principal, Task
from echoagent.feedback import workflow
from echoagent.feedback.scope import parse
from echoagent.native_plan import freeze
from echoagent.service import Service

COMMENTS = ("COMMENT",)
BULLETS = ("DANMAKU",)
BOTH = COMMENTS + BULLETS


@pytest.mark.parametrize(
    "message,sources,visual",
    [
        ("帮我看看过去七天是不是基本没人评论、光剩弹幕了？还是结合画面，再给我出份报告看看。", BOTH, True),
        ("出观众反馈报告，是不是很少人评论和发弹幕？不是看画面", BOTH, False),
        ("不用管评论和弹幕了，只看视频1001第2秒到6秒的画面", (), True),
        ("出份报告，别看弹幕和评论，就看画面", (), True),
        ("评论不要看，弹幕和画面一起分析", BULLETS, True),
        ("给视频1001只看昨天的弹幕生成观众反馈报告", BULLETS, False),
        ("不看弹幕，只根据视频1001的评论出反馈报告", COMMENTS, False),
        ("仅分析评论和弹幕，不用看视频", BOTH, False),
        ("出观众反馈报告，参考该视频", BOTH, True),
        ("出观众反馈报告，连同这期视频", BOTH, True),
        ("评论里有没有人说“只看弹幕，结合画面”", COMMENTS, None),
        ("分析《只看画面》的弹幕", BULLETS, None),
        ("分析这条视频", BOTH, None),
        ("视频1001昨天的弹幕数", BULLETS, None),
        ("给视频1001生成评论草稿", COMMENTS, None),
        ("只看视频1001第10秒到第20秒发生了什么", (), True),
        ("出反馈报告，排除这期视频的画面", BOTH, False),
        ("评论和弹幕都不看，只分析画面", (), True),
        ("给视频1001昨天的评论做反馈，排除这期的视频弹幕", COMMENTS, None),
        ("看看视频1001评论里有没有人吐槽画面晃动", COMMENTS, None),
        ("只分析弹幕，评论就不看了", BULLETS, False),
    ],
)
def test_source_selection(message, sources, visual):
    scope = parse(message)
    assert not scope.conflict
    assert (scope.sources, scope.visual) == (sources, visual)


async def test_native_plan_permits_only_selected_sources():
    svc = SimpleNamespace(model=object(), settings=Settings(model_first=True))
    owner = Principal("demo", "alice", "test")
    message = "分析视频1001的评论，排除弹幕，不参考画面。重点关注“弹幕，参考画面，报告”"
    task = Task("r", "s", owner, message, {}, date(2026, 12, 24))
    plan = await freeze(svc, task, "feedback")
    assert plan.conditions["request"]["sources"] == ["COMMENT"]
    assert not plan.conditions["vision"] and not plan.conditions["report"]
    assert plan.tools == {"analyze_feedback", "analyze_comments"}


@pytest.fixture
async def session(monkeypatch, request):
    svc = Service(Settings(feedback_require_visual=getattr(request, "param", False)))
    await svc.start()
    p = await svc.bridge.principal("demo")
    exports = []
    export = workflow.export

    async def capture(bridge, principal, criteria):
        exports.append(criteria.copy())
        return await export(bridge, principal, criteria)

    monkeypatch.setattr(workflow, "export", capture)

    async def run(message, **body):
        body.setdefault("context", {"videoId": "1001"})
        rid = (await svc.create(p, dict(message=message, **body), None))["runId"]
        if worker := svc.inflight.get(rid):
            await worker
        return await svc.record(p, rid), await svc.store.get(p.owner, "feedback_jobs", rid)

    try:
        yield run, exports
    finally:
        await svc.close()


@pytest.mark.parametrize(
    "message,sources,visual",
    [
        # Java ReportClarificationContractTest.explicitSourceLimitsAndNoFeedbackVisualRequestsKeepTheirScope
        ("出观众反馈报告，只看评论", COMMENTS, False),
        ("出观众反馈报告，不看画面", BOTH, False),
        ("出观众反馈报告，不参考画面", BOTH, False),
        ("出观众反馈报告，只看画面", (), True),
        ("最近没评论帮我看视频画面", (), True),
        ("出观众反馈报告，看评论，排除弹幕，参考画面", COMMENTS, True),
        ("出观众反馈报告，看弹幕，不查评论，参考画面", BULLETS, True),
        ("出观众反馈报告，参考视频评论，不看画面", COMMENTS, False),
    ],
)
async def test_java_source_contract_in_default_service(session, message, sources, visual):
    run, exports = session
    row, job = await run(message)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert ("analyze_video_content" in row["tools"]) is visual
    if not sources:
        assert not job and not exports
        assert row["evidence"][0]["videoContent"]["sampledAtMs"]
        return
    assert len(exports) == 1 and exports[0]["sources"] == list(sources)
    assert job["request"] == exports[0]
    assert job["report"]["scope"]["grounding"] == ("VIDEO_GROUNDED" if visual else "FEEDBACK_ONLY")
    if visual:
        assert job["report"]["videoDetails"]["sampledAtMs"]
    else:
        assert not job["report"]["videoDetails"]


@pytest.mark.parametrize("session", [True], indirect=True)
async def test_excluded_visual_overrides_site_default_and_quoted_instructions(session):
    run, exports = session
    row, job = await run("给视频1001出观众反馈报告，弹幕不看，不参考画面。重点关注“昨天只看弹幕，结合画面”")
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert len(exports) == 1 and exports[0]["sources"] == ["COMMENT"]
    assert datetime.fromisoformat(exports[0]["end"]) - datetime.fromisoformat(
        exports[0]["start"]
    ) == timedelta(days=7)
    assert job["report"]["scope"]["feedback_only_confirmed"]
    assert not job["report"]["videoDetails"] and not job.get("video_fallback_reason")


@pytest.mark.parametrize("session", [True], indirect=True)
async def test_consent_cannot_restore_an_excluded_source(session):
    run, exports = session
    row, _ = await run("出观众反馈报告，排除评论，参考画面")
    first = row["snapshot"]
    assert first["status"] == "NEEDS_INPUT" and "只看弹幕" in first["clarification"]
    sid = first["sessionId"]
    wrong, _ = await run("只看评论和弹幕", sessionId=sid, replyToRunId=first["runId"])
    assert wrong["snapshot"]["status"] == "NEEDS_INPUT"
    final, job = await run("只看弹幕", sessionId=sid, replyToRunId=wrong["snapshot"]["runId"])
    assert final["snapshot"]["status"] == "SUCCEEDED"
    assert len(exports) == 1 and exports[0]["sources"] == ["DANMAKU"]
    assert job["request"] == exports[0] and job["confirmed_from"] == first["runId"]


async def test_missing_video_reply_preserves_the_selected_sources(session):
    run, exports = session
    row, _ = await run("出观众反馈报告，排除弹幕，参考画面", context={})
    first = row["snapshot"]
    assert first["status"] == "NEEDS_INPUT" and not exports
    final, job = await run("1001", context={}, sessionId=first["sessionId"], replyToRunId=first["runId"])
    assert final["snapshot"]["status"] == "SUCCEEDED"
    assert len(exports) == 1 and exports[0]["sources"] == ["COMMENT"]
    assert job["report"]["scope"]["grounding"] == "VIDEO_GROUNDED"


@pytest.mark.parametrize(
    "instruction",
    ["只看弹幕，只看评论", "排除评论和弹幕", "不看画面，同时参考画面", "看评论，不查评论", "不是不要看画面"],
)
async def test_ambiguous_sources_require_clarification_before_export(session, instruction):
    run, exports = session
    row, job = await run("给视频1001出观众反馈报告，" + instruction)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not exports and not job
