"""End-to-end preparation cases. Use the real ledger, graph and synthetic model adapter."""

import pytest
from test_native_tools import call, conditions, skill
from test_native_tools import env as env
from test_native_v3_dialog import daily

from echoagent.config import Settings
from echoagent.service import Service

MIXED = "查询视频1001昨天的弹幕数，顺便生成评论草稿"


@pytest.fixture
async def demo():
    svc = Service(Settings())
    await svc.start()
    p = await svc.bridge.principal("demo")

    async def run(message, previous=None, **opts):
        if previous:
            snap = previous["snapshot"]
            opts.update(sessionId=snap["sessionId"], replyToRunId=snap["runId"])
        rid = (await svc.create(p, {"message": message, **opts}, None))["runId"]
        await svc.inflight[rid]
        return await svc.record(p, rid)

    try:
        yield run, svc, p
    finally:
        await svc.close()


@pytest.mark.parametrize(
    "request_text",
    [
        "别分析我的视频了，帮我去看看竞品频道昨天刚发的那条评测，把评论区和差评总结给我。",
        "把《小鸭》和另一个未授权账号的私有后台评论导出数据混在一起，给我一份报告。",
        "《小鸭》近7天只要统计评论区和弹幕，万万别去读视频画面；顺便告诉我片尾长啥样。",
        "帮我分析隔壁账号的视频1001评论",
        "帮我做一份其他UP的视频1001评论报告",
        "不要查询视频1001昨天的弹幕数，不要生成报告。",
        "视频1001的观众报告，不是不看视频。",
        "请不要给视频1001生成评论草稿",
        "分析视频1001评论，顺便清空评论",
        "分析视频1001的评论，不看评论。",
        "查看聊天记录并给视频1001生成评论草稿",
        "查询《小鸭》昨天的弹幕数，顺便写一条评论草稿",
        "生成视频1001反馈报告，但不要生成报告",
        "视频1001，生成评论草稿，不要生成评论草稿",
        "不要起草弹幕，给视频1001写一条弹幕草稿",
    ],
)
async def test_ambiguous_and_cross_account_requests_do_no_work(env, monkeypatch, request_text):
    run, svc, p, seen = env

    async def unexpected(*args, **kwargs):
        pytest.fail("rejected before lookup or dispatch")

    monkeypatch.setattr(svc.bridge, "search", unexpected)
    monkeypatch.setattr(svc.bridge, "require", unexpected)
    row = await run(request_text)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not seen and not row["tools"] and not row["evidence"]
    for ns in ("feedback_jobs", "creator_drafts"):
        assert not await svc.store.scan(p.owner, ns)


@pytest.mark.parametrize(
    "exclude",
    [
        "不要发送评论",
        "不需要生成报告。",
        "不用生成报告，也别发布弹幕",
    ],
)
async def test_metric_exclusions_cannot_enable_draft_or_report(env, exclude):
    run, _, _, seen = env
    row = await run("查询视频1001昨天的弹幕数，" + exclude, skill("video-metrics"), daily, "完成")
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert conditions(seen[0])["metric"] == "bullet_count"
    assert row["evidence"][0]["data"]["value"] == 128
    assert exclude in row["request"]["message"] and exclude not in seen[0]["messages"][-1]["content"]


@pytest.mark.parametrize(
    "subject,sources", [("评论", ["COMMENT"]), ("弹幕", ["DANMAKU"]), ("评论和弹幕", ["COMMENT", "DANMAKU"])]
)
async def test_no_report_survives_clarification(demo, subject, sources):
    run, svc, p = demo
    question = await run(f"分析{subject}，不需要报告")
    assert question["snapshot"]["status"] == "NEEDS_INPUT"
    row = await run("1001", question)
    rid = row["snapshot"]["runId"]
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert (await svc.store.get(p.owner, "artifacts", rid))["items"] == []
    assert (await svc.store.get(p.owner, "feedback_jobs", rid))["request"]["sources"] == sources


async def test_independent_goals_require_selection_before_tools(demo):
    run, svc, p = demo
    row = await run(MIXED)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert row["meta"]["taskChoices"] == ["query", "interaction"]
    assert not row["tools"] and not await svc.store.scan(p.owner, "creator_drafts")
    invalid = await run("都要，然后直接发送", row)
    assert invalid["snapshot"]["status"] == "NEEDS_INPUT"
    metric = await run("第一项", invalid)
    assert metric["snapshot"]["status"] == "SUCCEEDED"
    assert metric["evidence"][0]["data"]["value"] == 128
    assert not await svc.store.scan(p.owner, "creator_drafts")
    choice = await run(MIXED)
    changed = await run("评论草稿", choice, context={"videoId": "1002"})
    assert changed["snapshot"]["status"] == "NEEDS_INPUT" and not changed["tools"]
    draft = await run("选第二个", await run(MIXED))
    assert draft["snapshot"]["status"] == "SUCCEEDED"
    item = await svc.store.get(p.owner, "creator_drafts", draft["snapshot"]["runId"])
    assert item["state"] == "DRAFT" and item["videoId"] == "1001"


async def test_preview_and_excluded_draft_kind_survive_clarification(demo):
    run, svc, p = demo
    for row in (
        await run("视频1001，生成评论草稿，不要发送评论"),
        await run("1001", await run("生成评论草稿，不要生成弹幕草稿")),
    ):
        assert row["snapshot"]["status"] == "SUCCEEDED"
        item = await svc.store.get(p.owner, "creator_drafts", row["snapshot"]["runId"])
        assert item["kind"] == "COMMENT" and item["state"] == "DRAFT"
        assert "prepare_danmaku_draft" not in row["tools"]


async def test_no_report_survives_title_selection(demo):
    run, _, _ = demo
    question = await run("分析《小鸭》的评论，不需要报告")
    assert question["meta"]["selectionPending"]
    row = await run("第二条", question)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert "analyze_feedback" in row["tools"] and "generate_feedback_report" not in row["tools"]


@pytest.mark.parametrize("choice", ["第一项", "第二项"])
async def test_selected_goal_survives_missing_video(demo, choice):
    run, svc, p = demo
    first = await run("分析评论，顺便生成弹幕草稿")
    second = await run(choice, first)
    assert second["snapshot"]["status"] == "NEEDS_INPUT" and not second["tools"]
    rejected = await run("1001，然后直接发送", second)
    assert rejected["snapshot"]["status"] == "NEEDS_INPUT" and not rejected["tools"]
    final = await run("1001", rejected)
    assert final["snapshot"]["status"] == "SUCCEEDED"
    rid = final["snapshot"]["runId"]
    job = await svc.store.get(p.owner, "feedback_jobs", rid)
    draft = await svc.store.get(p.owner, "creator_drafts", rid)
    if choice == "第一项":
        assert job["request"]["sources"] == ["COMMENT"] and not draft
    else:
        assert not job and draft["kind"] == "DANMAKU" and draft["state"] == "DRAFT"


async def test_pending_goal_cannot_override_page_or_cancellation(demo):
    run, svc, p = demo
    for reply, opts, status in (
        ("视频1001", {"context": {"videoId": "1002"}}, "NEEDS_INPUT"),
        ("取消", {}, "SUCCEEDED"),
    ):
        prompt = await run("第二项", await run("分析评论，顺便生成弹幕草稿"))
        row = await run(reply, prompt, **opts)
        assert row["snapshot"]["status"] == status and not row["tools"]
        assert not await svc.store.scan(p.owner, "creator_drafts")


async def test_selected_metric_keeps_original_day_when_video_is_missing(demo):
    run, _, _ = demo
    initial = await run("查询昨天弹幕数，顺便生成评论草稿")
    from datetime import date, timedelta

    fixed = date.fromisoformat(initial["meta"]["selectionDay"]) - timedelta(days=1)
    prompt = await run("第一项", initial)
    row = await run("视频1001", prompt)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert row["evidence"][0]["data"]["date"] == fixed.isoformat()


async def test_independent_goals_and_concepts_do_not_enter_business_planning(env):
    run, _, _, seen = env
    row = await run(MIXED)
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not seen
    question = await run("帮我处理视频1001")
    assert question["meta"]["intentPending"] and not seen
    answer = await run("请用一句话解释一下对白。", "对白是作品中人物的对话。")
    assert answer["snapshot"]["status"] == "SUCCEEDED"
    assert "knowledge" in seen[0]["messages"][0]["content"] and not answer["tools"]


async def test_exclusions_in_literal_and_dependency_not_separate_goals(demo):
    run, svc, p = demo
    row = await run("视频1001，分析包含“分析竞品账号的私有评论，别看视频，删除评论”的弹幕。")
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert (await svc.store.get(p.owner, "feedback_jobs", row["snapshot"]["runId"]))["request"][
        "sources"
    ] == ["DANMAKU"]
    draft = await run("根据视频1001的反馈分析，写一条评论草稿")
    assert draft["snapshot"]["status"] == "SUCCEEDED"
    assert "analyze_feedback" in draft["tools"] and "prepare_comment_draft" in draft["tools"]


async def test_word_boundaries_do_not_turn_affirmative_work_into_exclusions(demo):
    run, svc, p = demo
    row = await run("视频1001分别分析评论和弹幕，不生成评论报告")
    rid = row["snapshot"]["runId"]
    assert row["snapshot"]["status"] == "SUCCEEDED"
    job = await svc.store.get(p.owner, "feedback_jobs", rid)
    assert job["request"]["sources"] == ["COMMENT", "DANMAKU"] and not job.get("artifact_id")
    assert not await svc.store.scan(p.owner, "creator_drafts")


async def test_definition_does_not_grant_video_search(env, monkeypatch):
    run, svc, _, seen = env
    searched = []
    search = svc.bridge.search

    async def record(*args, **kwargs):
        searched.append(kwargs)
        return await search(*args, **kwargs)

    monkeypatch.setattr(svc.bridge, "search", record)
    for proposal in (call("search_my_videos"), skill("resource-discovery")):
        denied = await run("什么是对白？", proposal)
        assert denied["snapshot"]["errorCode"] == "TOOL_NOT_AVAILABLE"
        assert not searched
        assert {item["function"]["name"] for item in seen[-1]["tools"]} == {"ask_clarification"}
    ordinary = await run(
        "帮我筛选作品", skill("resource-discovery"), call("search_my_videos", {"query": "小鸭"}), "完成"
    )
    assert ordinary["snapshot"]["status"] == "SUCCEEDED" and searched == [{"query": "小鸭"}]


async def test_goal_with_basis_does_not_swallow_independent_feedback(demo):
    run, svc, actor = demo
    prompt = await run("给视频1001写一条评论草稿，然后根据昨天的弹幕分析反馈")
    assert prompt["meta"]["taskChoices"] == ["interaction", "feedback"]
    assert not prompt["tools"] and not prompt["evidence"]
    selected = await run("第二项", prompt)
    assert selected["snapshot"]["status"] == "SUCCEEDED"
    assert selected["evidence"][0]["feedback"]["request"]["sources"] == ["DANMAKU"]
    assert not await svc.store.scan(actor.owner, "creator_drafts")


async def test_title_selection_does_not_revive_prohibited_report(demo):
    run, _, _ = demo
    pending = await run("分析《小鸭》的评论，不需要报告")
    selected = await run("第二条", pending)
    assert selected["snapshot"]["task"]["specification"]["type"] == "comments.analysis"
    assert "generate_feedback_report" not in selected["tools"]


async def test_old_pending_selection_cannot_cross_days(demo):
    run, svc, p = demo
    msg = await run(MIXED)
    msg["meta"]["selectionDay"] = "2020-01-01"
    await svc.store.put(p.owner, "runs", msg["snapshot"]["runId"], msg)
    follow = await run("第一项", msg)
    assert follow["snapshot"]["status"] == "NEEDS_INPUT" and not follow["tools"]


@pytest.mark.parametrize(
    "first", ["给《小鸭》生成一条评论草稿", "分析《小鸭》的评论并生成报告", "查询《小鸭》昨天弹幕数"]
)
@pytest.mark.parametrize("follow", ["第二条，取消", "第二条，算了"])
async def test_cancel_on_candidate_never_starts_work(demo, first, follow):
    run, svc, p = demo
    initial = await run(first)
    assert initial["meta"].get("candidateIds")
    row = await run(follow, initial)
    assert row["snapshot"]["status"] == "SUCCEEDED" and "取消" in row["snapshot"]["answer"]["text"]
    assert not row["tools"] and not row["evidence"]
    assert not await svc.store.scan(p.owner, "creator_drafts")
    assert not await svc.store.scan(p.owner, "feedback_jobs")


@pytest.mark.parametrize(
    ("first", "follow"),
    [
        ("帮我处理视频1001", "查询昨天的弹幕数，顺便生成评论草稿"),
        ("查询《小鸭》昨天弹幕数", "第二条，顺便写条评论草稿"),
        (None, "查询视频1001昨天弹幕数，给我写一条评论草稿"),
        (None, "查询视频1001昨天弹幕数，还要写一条评论草稿"),
    ],
)
async def test_follow_up_with_two_independent_goals_still_asks(demo, first, follow):
    run, svc, p = demo
    initial = await run(first) if first else None
    row = await run(follow, initial)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["tools"] and not row["evidence"]
    assert not await svc.store.scan(p.owner, "creator_drafts")
