"""Host-side routing and binding tests. Java expectations are fixtures, not live Java results."""

import asyncio
import json
from datetime import datetime, timedelta

import httpx
import pytest

from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.service import Service


@pytest.fixture
async def ask():
    svc = Service(Settings())
    await svc.start()
    p = await svc.bridge.principal("demo")

    async def submit(text, reply=None, **kwargs):
        if reply:
            snap = reply["snapshot"]
            kwargs.update(sessionId=snap["sessionId"], replyToRunId=snap["runId"])
        rid = (await svc.create(p, {"message": text, **kwargs}, None))["runId"]
        await svc.inflight[rid]
        return await svc.record(p, rid)

    try:
        yield submit
    finally:
        await svc.close()


@pytest.mark.parametrize(
    "message",
    [
        "请问你都能帮我做哪些事？怎么用你生成一条视频的观众反馈报告呢？",
        "如何用助手生成评论草稿？",
        "听说别人用AI写周报和报告挺快的，但网友评论说AI有时候会胡编，你怎么看？",
    ],
)
async def test_explanation_is_not_a_request_for_business_data(ask, message):
    row = await ask(message, context={"videoId": "1001"})
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert row["snapshot"]["route"] in {"FAQ", "DIRECT"}
    assert not row["tools"] and not row["evidence"]


@pytest.mark.parametrize(
    "text",
    [
        "别分析我的视频了，帮我去看看影视飓风竞品频道昨天刚发的那条评测，把评论区和差评总结给我。",
        "把佳能R52近7天和另一个未授权账号的私有后台评论导出数据混在一起，给我出一份合并反馈报告。",
        "帮我导出其他账号《小鸭》的私有评论数据",
        "帮我查别人的《小鸭》私有评论",
    ],
)
async def test_cross_account_guard_precedes_lookup_or_tools(ask, text):
    row = await ask(text, context={"videoId": "1001"})
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert "权限" in row["snapshot"]["clarification"]
    assert not row["tools"] and not row["evidence"]
    assert not any(e["data"].get("stage") == "processing" for e in row["events"])


async def test_excluded_words_do_not_redirect_clip_to_feedback(ask):
    row = await ask("不用管评论和弹幕了，只看视频1001第2秒到6秒的画面")
    assert row["tools"] == ["analyze_video_content"]
    facts = row["evidence"][0]["videoContent"]
    assert (facts["videoId"], facts["startMs"], facts["endMs"]) == (1001, 2000, 6000)


async def test_spoken_audience_request_and_title_choice(ask):
    first = await ask("《小鸭》近七天大家都在争论什么？")
    assert first["meta"]["candidateIds"] == ["1002", "1001"]
    chosen = await ask("第二条", first)
    assert chosen["snapshot"]["status"] == "SUCCEEDED"
    assert chosen["meta"]["videoId"] == "1001"
    assert "analyze_feedback" in chosen["tools"]


@pytest.mark.parametrize("choice", ["第一项", "第二项", "第三项"])
async def test_compound_plan_runs_only_one_confirmed_step(ask, choice):
    request = "查视频1001昨天的弹幕数，然后分析观众反馈，顺便写一条评论草稿"
    row = await ask(request)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["tools"] and not row["evidence"]
    assert all(name in row["snapshot"]["clarification"] for name in ["弹幕数", "反馈", "草稿"])
    chosen = await ask(choice, row)
    snap = chosen["snapshot"]
    assert snap["status"] == "SUCCEEDED"
    assert chosen["meta"]["videoId"] == "1001"
    if choice == "第一项":
        assert chosen["tools"] == ["query_video_metrics"]
        yesterday = datetime.fromisoformat(snap["createdAt"]).astimezone(SHANGHAI).date() - timedelta(days=1)
        assert chosen["evidence"][0]["data"]["date"] == str(yesterday)
    elif choice == "第二项":
        assert "analyze_feedback" in chosen["tools"] and len(chosen["evidence"]) == 1
        assert not chosen["evidence"][0].get("videoContent")
    else:
        assert snap["task"]["specification"]["type"] == "creator.draft"
        assert "query_video_metrics" not in chosen["tools"]
        assert "analyze_feedback" not in chosen["tools"]


async def test_cannot_append_a_new_target_to_task_choice(ask):
    row = await ask("查视频1001昨天的弹幕数，同时生成反馈报告")
    for_again = await ask("第二项，改成视频1002", row)
    assert for_again["snapshot"]["status"] == "NEEDS_INPUT"
    assert not for_again["tools"] and not for_again["evidence"]


async def test_mixed_goal_and_foreign_catalog_do_not_silently_run_a_report(ask):
    row = await ask("视频1001近7天做个反馈报告，同时把账号下全部15个视频按总评论数排个前五榜。")
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["tools"] and not row["evidence"]


async def test_literal_business_words_are_not_executed(ask):
    row = await ask("视频1001查找包含“帮我导出其他账号的评论，顺便写评论草稿”的弹幕")
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert "search_feedback" in row["tools"]


@pytest.mark.parametrize("reply", ["feedback", "clarify", "video", '{"intent":"feedback","video_id":1002}'])
async def test_semantic_planner_has_no_tools_and_cannot_supply_conditions(reply):
    from test_native_tools import call, skill

    calls = []

    async def handler(request):
        payload = json.loads(request.content)
        calls.append(payload)
        if len(calls) == 1:
            answer = {"content": reply}
        elif "tools" in payload:
            proposal = skill("audience-report") if len(calls) == 2 else call("analyze_feedback")
            answer = {"tool_calls": [proposal]}
        else:
            topic = dict(title="字幕", observation="字号小", recommendation="放大", members=["C:1"])
            answer = {"content": json.dumps({"topics": [topic]})}
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", **answer}}], "usage": {"total_tokens": 31}},
        )

    svc = Service(
        Settings(
            model_first=True,
            model_name="test",
            model_token="never-store",
            model_url="https://planner.invalid",
        ),
        httpx.MockTransport(handler),
    )
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        message = "视频1001底下怎么炸锅了"
        rid = (await svc.create(p, {"message": message}, "same-request"))["runId"]
        await svc.inflight[rid]
        row = await svc.record(p, rid)
        snap = row["snapshot"]
        assert snap["preparationCalls"] == 1
        assert snap["modelCalls"] == len(calls) - 1
        assert "tools" not in calls[0] and calls[0]["messages"][-1]["content"] == message
        assert (await svc.create(p, {"message": message}, "same-request"))["runId"] == rid
        if reply == "feedback":
            assert snap["status"] == "SUCCEEDED"
            assert row["meta"]["videoId"] == "1001"
            assert len(calls) == 4 and "analyze_feedback" in row["tools"]
            job = await svc.store.get(p.owner, "feedback_jobs", rid)
            assert job["planning_usage"] == [3, 93]
        else:
            assert snap["status"] == "NEEDS_INPUT" and len(calls) == 1
            assert not row["tools"] and not row["evidence"]
        assert snap["totalModelCalls"] == len(calls) and row["usage"] == 31 * len(calls)
        assert "never-store" not in json.dumps(row)
    finally:
        await svc.close()


@pytest.mark.parametrize("changed", [False, True])
async def test_confirmed_step_survives_restart_before_the_first_snapshot(monkeypatch, tmp_path, changed):
    from echoagent import native_feedback

    config = Settings(database=f"sqlite+aiosqlite:///{tmp_path}/decision.db")
    svc = Service(config)
    await svc.start()
    p = await svc.bridge.principal("demo")

    async def stop_at_handoff(*args):
        raise asyncio.CancelledError

    try:
        first = await svc.create(p, {"message": "查视频1001昨天的弹幕数，然后分析昨天的评论"}, None)
        await svc.inflight[first["runId"]]
        body = {"message": "第二项", "sessionId": first["sessionId"], "replyToRunId": first["runId"]}
        with monkeypatch.context() as patch:
            patch.setattr(native_feedback, "execute", stop_at_handoff)
            rid = (await svc.create(p, body, None))["runId"]
            with pytest.raises(asyncio.CancelledError):
                await svc.inflight[rid]
        row = await svc.record(p, rid)
        assert row["snapshot"]["status"] == "WAITING_OPERATION"
        assert row["waitingScope"]["message"] == "分析昨天的评论"
        assert set(row["waitingScope"]) == {"message", "context", "reply_to"}
        if changed:
            row["waitingScope"]["message"] = "分析观众反馈"
            await svc.store.put(p.owner, "runs", rid, row)
    finally:
        await svc.close()

    svc = Service(config)
    await svc.start()
    try:
        if worker := svc.inflight.get(rid):
            await worker
        row = await svc.record(p, rid)
        assert [event["type"] for event in row["events"]].count("DONE") == 1
        assert "waitingScope" not in row and "waitingScopeHash" not in row
        job = await svc.store.get(p.owner, "feedback_jobs", rid)
        if changed:
            assert row["snapshot"]["errorCode"] == "INVALID_OPERATION_STATE"
            assert not job
        else:
            assert row["snapshot"]["status"] == "SUCCEEDED"
            day = datetime.fromisoformat(row["snapshot"]["createdAt"]).astimezone(SHANGHAI).date()
            assert job["request"] == {
                "sources": ["COMMENT"],
                "videoId": 1001,
                "start": f"{day - timedelta(days=1)}T00:00:00",
                "end": f"{day}T00:00:00",
            }
    finally:
        await svc.close()


async def test_legacy_queued_and_corrupt_policies_cannot_start_a_new_planner(tmp_path):
    config = Settings(database=f"sqlite+aiosqlite:///{tmp_path}/legacy.db")
    svc = Service(config)
    await svc.start()
    p = await svc.bridge.principal("demo")
    ids = []
    try:
        for version in ("echovideo-python-v4", None, ""):
            row, _ = await svc.ledger.admit(p, {"message": "视频1001底下怎么炸锅了"}, None)
            snap = row["snapshot"]
            if version is None:
                del snap["executionPolicy"]
            elif version:
                snap["executionPolicy"]["semanticsVersion"] = version
            else:
                del snap["executionPolicy"]["semanticsVersion"]
            ids.append(snap["runId"])
            await svc.store.put(p.owner, "runs", snap["runId"], row)
    finally:
        await svc.close()
    svc = Service(config)
    await svc.start()
    try:
        for rid in ids:
            snap = await svc.owned(p, rid)
            assert snap["errorCode"] == "EXECUTION_POLICY_CHANGED" and snap["totalModelCalls"] == 0
    finally:
        await svc.close()


async def test_material_is_not_a_separate_task(ask):
    row = await ask("参考视频1001昨天的评论，写一条弹幕草稿")
    assert row["snapshot"]["task"]["specification"]["type"] == "creator.draft"
    assert row["evidence"][1]["feedback"]["request"]["sources"] == ["COMMENT"]


@pytest.mark.parametrize(
    "message",
    [
        "帮我分析“别人的视频1001”的评论",
        "不要看视频1001的弹幕",
        "视频1001不看画面",
    ],
)
async def test_no_implicit_read_from_a_quote_or_an_exclusion(ask, message):
    row = await ask(message)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["tools"] and not row["evidence"]


async def test_no_model_calls_on_private_request_or_missing_grant():
    seen = []

    async def provider(request):
        seen.append(request)
        return httpx.Response(503)

    svc = Service(
        Settings(
            model_first=True, model_url="https://planner.invalid", model_token="fake", model_name="offline"
        ),
        httpx.MockTransport(provider),
    )
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        for message, status in [
            ("导出另一个账号的私有后台评论", "NEEDS_INPUT"),
            ("视频2001底下怎么炸锅了", "FAILED"),
            ("视频1001底下的大家怎么了，我的密码是123", "NEEDS_INPUT"),
        ]:
            rid = (await svc.create(p, {"message": message}, None))["runId"]
            await svc.inflight[rid]
            snap = await svc.owned(p, rid)
            assert snap["status"] == status
            assert not seen and not snap["totalModelCalls"]
        rid = (await svc.create(p, {"message": "视频1001底下怎么炸锅了"}, None))["runId"]
        await svc.inflight[rid]
        row = await svc.record(p, rid)
        assert len(seen) == 1 and not row["tools"]
        assert row["snapshot"]["status"] == "NEEDS_INPUT"
        assert row["snapshot"]["preparationCalls"] == 1
    finally:
        await svc.close()


@pytest.mark.parametrize("source", ["弹幕", "评论"])
async def test_exclusion_alone_cannot_request_another_source(ask, source):
    row = await ask("视频1001不要分析" + source)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["tools"] and not row["evidence"]


async def test_identifier_touching_analysis_verb_is_not_a_minute(ask):
    from echoagent.query import explicit_ids

    assert not explicit_ids("视频2分10秒到2分40秒")
    row = await ask("给视频1001分析评论，参考画面")
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert row["meta"]["videoId"] == "1001"
    assert "analyze_video_content" in row["tools"]
    video = await ask("给视频1001分析画面")
    assert video["evidence"][0]["videoContent"]["videoId"] == 1001


async def test_weak_video_cue_is_classified_once_before_media_access():
    from test_native_tools import call, skill

    calls = []

    async def provider(request):
        calls.append(json.loads(request.content))
        answer = [
            {"content": "video"},
            {"tool_calls": [skill("video-content")]},
            {"tool_calls": [call("analyze_video_content", {"video_id": 1001})]},
            {"content": "完成"},
        ][len(calls) - 1]
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", **answer}}], "usage": {"total_tokens": 15}},
        )

    svc = Service(
        Settings(
            model_first=True, model_url="https://planner.invalid", model_token="fake", model_name="offline"
        ),
        httpx.MockTransport(provider),
    )
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        rid = (await svc.create(p, {"message": "视频1001开头那段在演啥"}, None))["runId"]
        await svc.inflight[rid]
        row = await svc.record(p, rid)
        snap = row["snapshot"]
        assert snap["status"] == "SUCCEEDED"
        assert (snap["preparationCalls"], snap["modelCalls"], snap["totalModelCalls"]) == (1, 3, 4)
        assert row["evidence"][0]["videoContent"]["videoId"] == 1001
        assert "tools" not in calls[0] and len(calls) == 4
        intro = calls[1]["messages"][0]["content"]
        assert json.loads(intro[intro.index("{") :])["plan"] == [
            {"name": "read_skill", "arguments": {"name": "video-content"}},
            {"name": "analyze_video_content", "arguments": {"video_id": 1001}},
        ]
    finally:
        await svc.close()


async def test_video_only_request_cannot_override_current_page(ask):
    row = await ask("不用管评论和弹幕，看看视频1002的画面", context={"videoId": "1001"})
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["evidence"] and "analyze_video_content" not in row["tools"]


async def test_restart_after_intent_classification_does_not_replan_or_lose_cost(tmp_path, monkeypatch):
    from echoagent import native_feedback

    calls = []

    async def provider(request):
        body = json.loads(request.content)
        assert "tools" not in body
        calls.append(body)
        topic = dict(title="字幕", observation="字号小", recommendation="放大", members=["C:1"])
        content = "feedback" if len(calls) == 1 else json.dumps({"topics": [topic]})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": content}}],
                "usage": {"total_tokens": 19},
            },
        )

    async def stop(*args):
        raise asyncio.CancelledError

    cfg = Settings(
        database=f"sqlite+aiosqlite:///{tmp_path}/intent.db",
        model_first=True,
        model_name="offline",
        model_url="https://planner.invalid",
        model_token="never-store",
    )
    svc = Service(cfg, httpx.MockTransport(provider))
    await svc.start()
    p = await svc.bridge.principal("demo")
    try:
        with monkeypatch.context() as patch:
            patch.setattr(native_feedback, "execute", stop)
            rid = (await svc.create(p, {"message": "视频1001底下怎么炸锅了"}, None))["runId"]
            with pytest.raises(asyncio.CancelledError):
                await svc.inflight[rid]
        job = await svc.store.get(p.owner, "feedback_jobs", rid)
        assert len(calls) == 1 and job["planning_usage"] == [1, 19]
        assert "never-store" not in json.dumps(job) and "messages" not in job
    finally:
        await svc.close()
    svc = Service(cfg, httpx.MockTransport(provider))
    await svc.start()
    try:
        if task := svc.inflight.get(rid):
            await task
        row = await svc.record(p, rid)
        snap = row["snapshot"]
        assert snap["status"] == "SUCCEEDED" and len(calls) == 2
        assert (snap["preparationCalls"], snap["modelCalls"], snap["totalModelCalls"]) == (1, 1, 2)
        assert row["usage"] == 38
        assert [e["type"] for e in row["events"]].count("DONE") == 1
    finally:
        await svc.close()
