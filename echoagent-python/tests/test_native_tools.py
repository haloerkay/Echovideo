"""Use actual graph, ledger, bridge and HTTP adapter with a scripted offline provider."""

import asyncio
import json

import httpx
import pytest

from echoagent import catalog, interaction
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service
from echoagent.video.bridge import video


def call(name, args=None, cid="a"):
    return {"type": "function", "id": cid, "function": {"name": name, "arguments": json.dumps(args or {})}}


def skill(name):
    return call("read_skill", {"name": name})


def facts(body, i=-1):
    return json.loads(body["messages"][i]["content"])


def conditions(body):
    text = body["messages"][0]["content"]
    return json.loads(text[text.index("{") :])["confirmed_conditions"]


@pytest.fixture
async def env():
    script = []
    seen = []

    async def handler(request):
        assert request.url.host == "model.invalid"
        assert b"tenantId" not in request.content and b"userId" not in request.content
        assert b"token-for-provider" not in request.content
        payload = json.loads(request.content)
        seen.append(payload)
        if "tools" not in payload:
            response = json.dumps(
                {
                    "topics": [
                        dict(title="字幕", observation="字幕小", recommendation="放大字幕", members=["C:1"])
                    ]
                }
            )
        else:
            item = script.pop(0)
            response = item(payload) if callable(item) else item
            if asyncio.iscoroutine(response):
                response = await response
        if isinstance(response, str):
            msg = {"content": response}
        else:
            msg = {"tool_calls": response if isinstance(response, list) else [response]}
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", **msg}}], "usage": {"total_tokens": 33}}
        )

    svc = Service(
        Settings(
            model_first=True,
            model_name="test",
            model_token="token-for-provider",
            model_url="https://model.invalid",
        ),
        httpx.MockTransport(handler),
    )
    await svc.start()
    p = await svc.bridge.principal("demo")

    async def run(text, *actions, **opts):
        script.extend(actions)
        snap = await svc.create(p, {"message": text, **opts}, None)
        await svc.inflight[snap["runId"]]
        row = await svc.store.get(p.owner, "runs", snap["runId"])
        assert "token-for-provider" not in json.dumps(row)
        assert not script, row["snapshot"]
        return row

    try:
        yield run, svc, p, seen
    finally:
        await svc.close()


def test_frozen_schemas_match_and_resources_are_data_only():
    assert catalog.GUIDES.keys() == catalog.SKILLS.keys()
    assert catalog.DESCRIPTIONS.keys() == catalog.TOOLS
    schemas = catalog.definitions(catalog.TOOLS, catalog.SKILLS)
    assert len(schemas) == 21
    for entry in schemas:
        f = entry["function"]
        if f["name"] == "read_skill":
            assert len(f["parameters"]["properties"]["name"].pop("enum")) == 8
        assert f["parameters"] == catalog.BASELINE["tools"][f["name"]]["inputSchema"]
    active = {"video-metrics"}
    ref = {"name": "video-metrics", "resource": "metric-semantics", "limit": 2}
    assert catalog.read_skill(ref, active, catalog.TOOLS)["page"]["text"] == "bu"
    for bad in [dict(ref, resource="../../etc"), {"name": "video-metrics", "offset": 1}]:
        with pytest.raises(AgentError):
            catalog.validate([call("read_skill", bad)], active)
    with pytest.raises(AgentError):
        catalog.validate([call("read_skill", ref)], set())


@pytest.mark.parametrize(
    "raw",
    [
        '{"limit":1,"limit":2}',
        '{"start_date":"2026-03-22"}',
        '{"start_date":"2026-03-22","end_date":"2026-03-22"}',
        '{"start_date":"2026-02-31","end_date":"2026-03-22"}',
        '{"offset":1.0}',
        '{"query":"   "}',
        '{"owner":"a"}',
    ],
)
def test_reject_bad_json_shapes(raw):
    item = call("search_my_videos")
    item["function"]["arguments"] = raw
    with pytest.raises(AgentError):
        catalog.validate([item], {"resource-discovery"})


async def test_metric_batch_receipts_follow_user_order_and_recall_stays_direct(env):
    run, _, _, seen = env

    def batch(data):
        c = conditions(data)
        return [
            call("query_video_metrics", dict(date=d, metric="bullet_count", video_id=1001), str(i))
            for i, d in enumerate(reversed(c["dates"]))
        ]

    row = await run("视频1001昨天和前天的弹幕数分别是多少", skill("video-metrics"), batch, "99999条")
    assert row["snapshot"]["status"] == "SUCCEEDED", row["snapshot"]
    assert "99999" not in row["snapshot"]["answer"]["text"]
    assert [e["data"]["date"] for e in row["evidence"]] == conditions(seen[0])["dates"]
    assert [m["tool_call_id"] for m in seen[-1]["messages"][-2:]] == ["0", "1"]
    row = await run("视频1001昨天有多少条弹幕", skill("video-metrics"), batch, "done")
    again = await run("上轮弹幕数是多少", sessionId=row["snapshot"]["sessionId"])
    assert again["meta"]["sourceRunId"] == row["snapshot"]["runId"]


async def test_query_scope_fails_before_any_adapter_call(env, monkeypatch):
    run, svc, _, _ = env
    calls = []

    async def metric(*args):
        calls.append(args)
        return 123

    monkeypatch.setattr(svc.bridge, "demo_metric", metric)

    def batch(data):
        return [
            call("query_video_metrics", dict(date=d, metric="bullet_count", video_id=1001 + i), str(i))
            for i, d in enumerate(conditions(data)["dates"])
        ]

    row = await run("视频1001昨天和前天的弹幕数分别是多少", skill("video-metrics"), batch)
    assert row["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION" and not calls
    forged = await run("视频1001昨天弹幕数", "123条")
    assert forged["snapshot"]["errorCode"] == "EVIDENCE_REQUIRED"
    other = await run("视频2001昨天弹幕数")
    assert other["snapshot"]["errorCode"] == "FORBIDDEN"


async def test_overview_history_and_discovery(env):
    run, _, _, seen = env
    row = await run(
        "视频1001弹幕数", skill("danmaku-analysis"), lambda b: call("query_danmaku", conditions(b))
    )
    assert row["evidence"][0]["analysis"]["totalMessages"] == 120
    out = await run(
        "查看聊天记录",
        skill("resource-discovery"),
        call("read_history"),
        sessionId=row["snapshot"]["sessionId"],
    )
    assert "120" in out["snapshot"]["answer"]["text"] and "120 条" not in str(seen[-1])
    assert out["meta"]["historyAccess"][0]["videoId"] == "1001"
    page = await run(
        "查看我的视频", skill("resource-discovery"), call("search_my_videos", {"query": "小鸭"}), "ok"
    )
    assert "小鸭" in page["snapshot"]["answer"]["text"]


async def test_video_report_bindings_and_transcript(env):
    run, svc, p, _ = env
    analyze = call("analyze_video_content", dict(video_id=1001, start_ms=0, end_ms=5000))
    row = await run(
        "给视频1001生成0到5秒的内容报告",
        skill("video-content"),
        analyze,
        lambda b: call("create_video_report", {"evidence_id": facts(b)["evidence_id"]}),
    )
    assert row["snapshot"]["status"] == "SUCCEEDED", row["snapshot"]
    eid = row["evidence"][0]["id"]
    invalid = await run(
        "给视频1001生成0到5秒的内容报告",
        skill("video-content"),
        analyze,
        call("create_video_report", {"evidence_id": eid}),
        sessionId=row["snapshot"]["sessionId"],
    )
    assert invalid["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION"
    changed = await run("视频1001在0到10秒的画面", skill("video-content"), analyze)
    assert changed["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION"
    version = (await video(svc).identity(p, "1001"))["asset"]["sourceVersion"]
    out = await run(
        "读刚才的转写",
        skill("video-content"),
        call("read_video_transcript", {"query": "例子"}),
        context={"videoId": "1001", "sourceVersion": version, "playbackMs": 45000},
    )
    assert out["evidence"][0]["transcript"]["fragments"]


@pytest.mark.parametrize(
    "kind,tool",
    [
        ("COMMENT", "prepare_comment_draft"),
        ("DANMAKU", "prepare_danmaku_draft"),
        ("COMMENT", "prepare_creator_interactions"),
    ],
)
async def test_only_preview_can_be_written(env, kind, tool, monkeypatch):
    run, svc, p, _ = env
    sent = []

    async def publish(*args):
        sent.append(args)

    monkeypatch.setattr(svc.bridge, "publish", publish)

    def preview(body):
        item = {"text": "想看下一期吗？"}
        if kind == "DANMAKU":
            item["playback_ms"] = 2000
        args = dict(video_id=1001, video_evidence_id=facts(body)["evidence_id"], items=[item])
        if tool == "prepare_creator_interactions":
            args["kind"] = kind
        return call(tool, args)

    label = "评论" if kind == "COMMENT" else "弹幕"
    row = await run(
        "给视频1001写" + label + "草稿",
        skill("smart-" + kind.lower()),
        call("analyze_video_content", {"video_id": 1001}),
        preview,
    )
    assert row["snapshot"]["status"] == "SUCCEEDED", row["snapshot"]
    draft = await interaction._owned(svc, p, row["snapshot"]["runId"])
    assert draft["state"] == "DRAFT" and draft["basis"]["videoEvidenceId"] == row["evidence"][0]["id"]
    bad = await run("给视频1001写评论草稿", skill("smart-comment"), call("publish"))
    assert bad["snapshot"]["errorCode"] == "TOOL_NOT_AVAILABLE" and not sent


@pytest.mark.parametrize("path", ["materials", "sources", "legacy"])
async def test_feedback_report_and_bound_history(env, path):
    run, svc, p, seen = env
    if path == "materials":
        actions = [
            call("prepare_feedback_materials"),
            lambda b: call("generate_feedback_report", {"materials_id": facts(b)["materials_id"]}),
        ]
    elif path == "sources":
        actions = [
            [call("analyze_comments"), call("analyze_danmaku", cid="b")],
            lambda b: call(
                "create_feedback_report",
                {
                    "comment_evidence_id": facts(b, -2)["evidence_id"],
                    "danmaku_evidence_id": facts(b)["evidence_id"],
                },
            ),
        ]
    else:
        actions = [
            call("analyze_feedback"),
            lambda b: call("create_feedback_report", {"evidence_id": facts(b)["evidence_id"]}),
        ]
    row = await run("给视频1001生成观众反馈报告", skill("audience-report"), *actions)
    snap = row["snapshot"]
    assert snap["status"] == "SUCCEEDED", snap
    job = await svc.store.get(p.owner, "feedback_jobs", snap["runId"])
    assert job["phase"] == "READY" and job["model_calls"] == 1
    before = len(seen)
    old = await run(
        "在上次报告里搜索“字幕”",
        skill("resource-discovery"),
        lambda b: call("read_report", conditions(b)),
        lambda b: call("search_feedback", dict(result_id=facts(b)["evidence_id"], query="字幕")),
        sessionId=snap["sessionId"],
    )
    assert len(seen) - before == 3  # search_feedback is a terminal host answer, as in Java.
    assert old["snapshot"]["answer"]["userOnlyText"] is True
    assert "命中 2 条" in old["snapshot"]["answer"]["text"]


async def test_cancel_while_planner_is_running_stops_next_dispatch(env, monkeypatch):
    run, svc, p, seen = env
    start = asyncio.Event()
    done = asyncio.Event()

    async def paused(_):
        start.set()
        await done.wait()
        return call("analyze_video_content", {"video_id": 1001})

    task = asyncio.create_task(run("给视频1001写评论草稿", skill("smart-comment"), paused))
    await asyncio.wait_for(start.wait(), timeout=3)
    rid = next(iter(svc.inflight))
    await svc.ledger.stop(p.owner, rid, cancel=True)
    done.set()
    row = await task
    assert row["snapshot"]["status"] == "CANCELLED" and len(seen) == 2
    assert not await svc.store.get(p.owner, "creator_drafts", rid)


async def test_model_can_clarify_but_cannot_request_password_or_enable_unrelated_skill(env):
    run, _, _, _ = env
    row = await run("找点灵感", call("ask_clarification", {"question": "希望面向什么观众？"}))
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    secret = await run("找点灵感", call("ask_clarification", {"question": "请给密码"}))
    assert secret["snapshot"]["errorCode"] == "INVALID_ANSWER"
    unrelated = await run("给视频1001写评论草稿", skill("resource-discovery"))
    assert unrelated["snapshot"]["errorCode"] == "TOOL_NOT_AVAILABLE"


async def test_feedback_draft_needs_actual_video_and_topic_evidence(env):
    run, svc, p, _ = env

    def preview(body):
        evidence = [json.loads(m["content"]) for m in body["messages"] if m["role"] == "tool"]
        v, f = evidence[-2:]
        return call(
            "prepare_comment_draft",
            dict(
                video_id=1001,
                video_evidence_id=v["evidence_id"],
                feedback_evidence_id=f["evidence_id"],
                items=[dict(text="大家对字幕还有什么建议？", feedback_topic_id=f["topics"][0]["id"])],
            ),
        )

    row = await run(
        "根据观众反馈给视频1001写评论草稿",
        skill("smart-comment"),
        call("analyze_video_content", {"video_id": 1001}),
        call("analyze_feedback"),
        preview,
    )
    draft = await interaction._owned(svc, p, row["snapshot"]["runId"])
    assert draft["basis"]["feedbackEvidenceId"] == row["evidence"][1]["id"]
    assert len(draft["basis"]["itemTopics"]) == 1


async def test_video_feedback_report_and_history_topic_recheck(env):
    run, _, _, _ = env

    def generate(body):
        replies = [json.loads(m["content"]) for m in body["messages"] if m["role"] == "tool"]
        v, m = replies[-2:]
        return call(
            "generate_feedback_report",
            {"materials_id": m["materials_id"], "video_evidence_id": v["evidence_id"]},
        )

    row = await run(
        "视频1001结合画面生成观众反馈报告",
        skill("audience-report"),
        call("analyze_video_content", {"video_id": 1001}),
        call("prepare_feedback_materials"),
        generate,
    )
    assert row["snapshot"]["status"] == "SUCCEEDED", row["snapshot"]
    sid = row["snapshot"]["sessionId"]
    old = await run(
        "查看上次报告的第一个主题",
        skill("resource-discovery"),
        lambda b: call("read_report", conditions(b)),
        lambda b: call(
            "read_result", {"result_id": facts(b)["evidence_id"], "section": "topics", "limit": 1}
        ),
        "done",
        sessionId=sid,
    )
    assert "字幕" in old["snapshot"]["answer"]["text"]
    assert old["meta"]["videoEvidence"] == row["meta"]["videoEvidence"]


async def test_waiting_auth_restores_meter_and_snapshot_without_replaying_planner(env, monkeypatch):
    run, svc, p, seen = env
    original = svc.bridge.require
    expired = False

    async def guarded(*args, **kwargs):
        if expired:
            raise AgentError("AUTH_CONTEXT_EXPIRED")
        await original(*args, **kwargs)

    monkeypatch.setattr(svc.bridge, "require", guarded)

    def lost_auth(body):
        nonlocal expired
        expired = True
        return call("generate_feedback_report", {"materials_id": facts(body)["materials_id"]})

    row = await run(
        "视频1001观众反馈报告", skill("audience-report"), call("prepare_feedback_materials"), lost_auth
    )
    rid = row["snapshot"]["runId"]
    assert row["snapshot"]["status"] == "WAITING_OPERATION"
    job = await svc.store.get(p.owner, "feedback_jobs", rid)
    expired = False
    await svc.resume(p, rid)
    await svc.inflight[rid]
    current = await svc.owned(p, rid)
    assert current["status"] == "SUCCEEDED" and current["totalModelCalls"] == len(seen) == 4
    assert job["manifest"] == (await svc.store.get(p.owner, "feedback_jobs", rid))["manifest"]


async def test_quick_analysis_source_selection_and_refusal_of_arbitrary_analysis_id(env):
    run, _, _, _ = env
    row = await run("分析视频1001的评论", skill("comment-analysis"), call("analyze_comments"))
    assert row["evidence"][0]["feedback"]["request"]["sources"] == ["COMMENT"]
    bad = await run(
        "分析视频1001的评论",
        skill("comment-analysis"),
        call("analyze_feedback", {"analysis_id": row["snapshot"]["runId"]}),
    )
    assert bad["snapshot"]["errorCode"] == "TASK_CONSTRAINT_VIOLATION"
    bad = await run("分析视频1001的评论", skill("comment-analysis"), call("analyze_danmaku"))
    assert bad["snapshot"]["errorCode"] == "TOOL_NOT_AVAILABLE"
