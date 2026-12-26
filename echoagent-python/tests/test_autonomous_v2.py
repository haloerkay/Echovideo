"""Exercise autonomous-v2 through admission, the real guided loop, waiting jobs and delivery."""

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from test_autonomous_v1 import Provider, config, run
from test_checkpoints_v6 import interrupt, settled
from test_plan_proposal import payload

from echoagent import history, video
from echoagent.business import SHANGHAI
from echoagent.contracts import AgentError
from echoagent.feedback import workflow as audience
from echoagent.service import Service
from echoagent.task_view import AUTONOMOUS_VERSION
from echoagent.video.bridge import video as media

CLIP = "视频1001第2秒到第6秒的画面是什么？"
REPORT = "视频1001昨天的评论和弹幕，结合第2秒至第6秒画面生成反馈报告"
TEXT = "给视频1001出昨天的评论反馈报告"
OPEN = "打开刚才的评论反馈报告"
DRAFT = "视频1001第2秒至第6秒，参考昨天的评论区反馈给我拟2条弹幕草稿"


class Script(Provider):
    def __init__(self, scripted):
        super().__init__()
        self.scripted = scripted
        self.offered = set()

    async def __call__(self, request):
        data = json.loads(request.content)
        if data.get("response_format", {}).get("json_schema", {}).get("name") == "plan_v1":
            return await super().__call__(request)
        self.offered.update(f["function"]["name"] for f in data.get("tools", []))
        response = self.scripted(request).json()
        for call in response["choices"][0]["message"].get("tool_calls", []):
            fn = call["function"]
            name = fn["name"]
            args = {**json.loads(fn["arguments"]), **self.rewrite.get(name, {})}
            self.calls.append((name, args))
            fn["arguments"] = json.dumps(args)
        return httpx.Response(200, json=response)


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from blind_provider import MockStrongModel

    return Script(MockStrongModel())


@asynccontextmanager
async def opened(fake, settings):
    svc = Service(settings, httpx.MockTransport(fake))
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        yield svc, p, fake
    finally:
        await svc.close()


@pytest.fixture
async def agent(fake):
    async with opened(fake, config()) as actors:
        yield actors


async def ask(agent, intent, message, prior=None, **kwargs):
    agent[2].plan = payload(intent)
    return await run(agent, message, prior, **kwargs)


def accepted(row, intent):
    snap = row["snapshot"]
    assert snap["status"] == "SUCCEEDED", (snap["errorCode"], row.get("planning"), snap.get("clarification"))
    assert row["planning"] == dict(mode="autonomous", intent=intent, reason=None)
    assert (
        snap["executionPolicy"]["semanticsVersion"]
        == AUTONOMOUS_VERSION
        == "echovideo-python-v9-autonomous-v3"
    )
    assert snap["preparationCalls"] == 1
    assert sum("proposal" in x for x in row["observations"]) == 1
    return row["evidence"][0]


async def no_output(agent):
    svc, p, _ = agent
    for space in ("feedback_jobs", "artifacts", "creator_drafts"):
        assert not await svc.store.scan(p.owner, space)


@pytest.mark.parametrize(
    ("prompt", "intent", "interval"),
    [
        (CLIP, "video", [2000, 6000]),
        ("请看1001这条视频第十二秒到第十六秒的镜头", "video", [12000, 16000]),
        ("生成视频1001第2秒至第6秒内容报告", "video_report", [2000, 6000]),
        ("分析视频1002全片画面", "video", [0, 31000]),
    ],
)
async def test_clip_is_bounded_before_sampling(agent, prompt, intent, interval):
    svc, p, fake = agent
    row = await ask(agent, intent, prompt)
    facts = accepted(row, intent)["videoContent"]
    assert [facts["startMs"], facts["endMs"]] == interval
    assert facts["sourceVersion"] == (await media(svc).source(p, row["meta"]["videoId"]))["sourceVersion"]
    assert fake.calls[1][1] == dict(video_id=facts["videoId"], start_ms=interval[0], end_ms=interval[1])
    bucket = await svc.store.get(p.owner, "artifacts", row["snapshot"]["runId"])
    assert len(bucket["items"]) == int(intent == "video_report")


async def test_rebind_interval_on_new_video_and_reject_shorter_source(agent):
    first = await ask(agent, "video", CLIP)
    second = await ask(agent, "video", "换成视频1002，看同一个区间", first)
    facts = accepted(second, "video")["videoContent"]
    assert (facts["videoId"], facts["startMs"], facts["endMs"]) == (1002, 2000, 6000)
    assert facts["sourceVersion"] != first["evidence"][0]["videoContent"]["sourceVersion"]
    long = await ask(agent, "video", "描述视频1001第30秒到第42秒画面")
    short = await ask(agent, "video", "换成视频1002，看同一个区间", long)
    assert short["snapshot"]["status"] == "NEEDS_INPUT" and not short.get("toolSpans")


@pytest.mark.parametrize(
    ("intent", "message"),
    [
        ("video", "视频1002第28秒至第32秒画面"),
        ("video", "视频1001第1秒至第122秒画面"),
        ("video", "描述视频1001的画面"),
        ("video", "描述视频1001全片第1秒到第2秒的画面"),
        ("video_report", "视频1002第6秒到第5秒的内容报告"),
        ("video_report", "视频1002第19秒到第45秒的视频内容报告"),
        ("report", "视频1001昨天评论反馈结合第1秒至第80秒画面做反馈报告"),
        ("report", "视频1001昨天的评论和弹幕，结合画面生成反馈报告"),
        ("report", "视频1001昨天的评论和弹幕，不要看画面但结合画面生成反馈报告"),
        ("report", "视频1001第2秒到第3秒的评论反馈报告"),
        ("draft", "视频1001第2秒到第6秒拟0条弹幕草稿"),
        ("draft", "视频1001第2秒到第6秒拟11条弹幕草稿"),
        ("draft", "视频1001第2秒到第6秒拟两条弹幕草稿，必须三条"),
        ("draft", "给视频1001拟弹幕草稿"),
        ("draft", "给视频1001拟一条弹幕草稿"),
        ("draft", "视频1001第2秒到第86秒拟两条评论草稿"),
    ],
)
async def test_unbound_requests_never_read_frames_or_create_jobs(agent, monkeypatch, intent, message):
    svc, _, fake = agent
    sample = AsyncMock(side_effect=AssertionError("no sampling permitted"))
    monkeypatch.setattr(media(svc), "sample", sample)
    row = await ask(agent, intent, message)
    assert row["snapshot"]["status"] == "NEEDS_INPUT", row.get("planning")
    assert not fake.calls and not row.get("toolSpans")
    sample.assert_not_awaited()
    await no_output(agent)


@pytest.mark.parametrize(("intent", "message"), [("video", CLIP), ("report", REPORT), ("draft", DRAFT)])
async def test_empty_sample_receipt_cannot_ground_followup_calls(agent, monkeypatch, intent, message):
    svc, p, fake = agent
    original = video.analyze

    async def damaged(*args, **kwargs):
        facts = await original(*args, **kwargs)
        facts.update(sampledAtMs=[], moments=[])
        return facts

    monkeypatch.setattr(video, "analyze", damaged)
    row = await ask(agent, intent, message)
    assert row["snapshot"]["errorCode"] == "INVALID_EVIDENCE"
    assert fake.calls[-1][0] == "analyze_video_content" and not row["evidence"]
    assert not await svc.store.scan(p.owner, "creator_drafts")
    assert not await svc.store.scan(p.owner, "artifacts")


async def test_draft_rejects_different_feedback_source_before_preview(agent, monkeypatch):
    from echoagent import feedback

    original = feedback.prepare_for_draft

    async def changed(svc, task, vid, request):
        facts = await original(svc, task, vid, request)
        facts["request"]["sources"] = ["DANMAKU"]
        return facts

    monkeypatch.setattr(feedback, "prepare_for_draft", changed)
    row = await ask(agent, "draft", DRAFT)
    assert row["snapshot"]["errorCode"] == "INVALID_EVIDENCE"
    assert agent[2].calls[-1][0] == "analyze_feedback"
    await no_output(agent)


@pytest.mark.parametrize(
    ("intent", "message"),
    [
        ("report", "给视频1001做昨天9点之后的评论反馈报告"),
        ("feedback", "视频1001不要获取评论，只帮我写两条回复"),
        ("feedback", "视频1001不要拉取弹幕，分析观众反馈"),
    ],
)
async def test_unresolved_negative_source_or_partial_hour_cannot_export(agent, intent, message):
    row = await ask(agent, intent, message)
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not agent[2].calls
    await no_output(agent)


@pytest.mark.parametrize("selector", ["T2", "C:1", "观察"])
async def test_history_does_not_substitute_summary_for_unsupported_selector(agent, selector):
    prior = await ask(agent, "report", TEXT)
    row = await ask(agent, "history", "打开刚才的评论反馈报告 " + selector, prior)
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not row.get("toolSpans")


async def test_report_after_intervening_clip_on_same_video(agent):
    first = await ask(agent, "report", TEXT)
    clip = await ask(agent, "video", CLIP, first)
    result = await ask(agent, "history", "打开之前视频1001的评论反馈报告", clip)
    assert accepted(result, "history")["lookup"]["data"]["source_run_id"] == first["snapshot"]["runId"]


@pytest.mark.parametrize(
    "message", ["视频2001昨天都有哪些吐槽", "给视频2001生成昨天的观众意见报告", "视频2001的粉丝反馈报告"]
)
async def test_private_feedback_precedes_proposal_even_for_readable_video(agent, message):
    row = await ask(agent, "report", message)
    assert row["snapshot"]["errorCode"] == "FORBIDDEN" and not agent[2].prompts
    await no_output(agent)


@pytest.mark.parametrize(
    ("intent", "message"),
    [
        ("video", "视频1001不要看第2秒到第6秒的画面"),
        ("video", "视频1001分析第2秒到第6秒以外的画面"),
        ("video_report", "视频1001第2秒到第6秒的画面，不要生成视频内容报告"),
        ("video_report", "打开上次视频1001第2秒到第6秒的内容报告"),
        ("report", "请生成视频1001昨天00:02到00:06片段的弹幕反馈报告"),
        ("report", "请生成视频1001昨天2s到6s的弹幕反馈报告"),
        ("report", "视频1001近24小时的弹幕和评论生成反馈报告"),
        ("report", "打开视频1001的评论反馈报告"),
        ("report", "回读视频1001的反馈报告"),
        ("report", "查看视频1001上一份观众反馈报告"),
        ("draft", "根据近1小时的反馈给视频1001拟一条评论草稿"),
        ("draft", "根据视频1001结尾画面给我写一条评论草稿"),
        ("draft", "视频1001按片尾场景拟一条评论草稿"),
        ("draft", "请生成两条评论的反馈报告，视频1001"),
        ("feedback", "视频1001请写两条评论"),
        ("feedback", "请给视频1001拟两条评论"),
        ("conversation", REPORT),
        ("transcript", DRAFT),
        # Explicit ranges can bind a live source in v3. A missing range still cannot.
        ("transcript", "请查看视频1001的转写"),
    ],
)
async def test_wrong_operation_or_time_cannot_widen_a_request(agent, intent, message):
    row = await ask(agent, intent, message)
    assert row["snapshot"]["status"] == "NEEDS_INPUT", row["planning"]
    assert not agent[2].calls
    await no_output(agent)


async def test_consent_only_removes_the_missing_visual_requirement(agent, monkeypatch):
    svc, p, _ = agent
    monkeypatch.setattr(video, "analyze", AsyncMock(side_effect=AgentError("VIDEO_CONTENT_UNAVAILABLE", 503)))
    first = await ask(
        agent, "feedback", "视频1001昨天的评论和弹幕，结合第2秒到第6秒的画面总结大家的意见，不要做报告"
    )
    assert first["snapshot"]["status"] == "NEEDS_INPUT"
    rid = first["snapshot"]["runId"]
    job = await svc.store.get(p.owner, "feedback_jobs", rid)
    assert job["report_requested"] is False
    second = await run(agent, "只看评论和弹幕", first, replyToRunId=rid)
    assert second["snapshot"]["status"] == "SUCCEEDED"
    assert second["evidence"][0]["feedback"]["request"] == job["request"]
    assert not any("report" in t for t in second["tools"])
    assert not (await svc.store.get(p.owner, "artifacts", second["snapshot"]["runId"]))["items"]


async def test_history_mismatched_second_page_never_delivered(agent, monkeypatch):
    first = await ask(agent, "report", TEXT)
    calls = 0
    original = history.read_result

    async def corrupt(*args, **kwargs):
        nonlocal calls
        calls += 1
        data = await original(*args, **kwargs)
        if calls == 2:
            data["request"]["sources"] = ["DANMAKU"]
            data["content"]["summary"] = "forged"
        return data

    monkeypatch.setattr(history, "read_result", corrupt)
    row = await ask(agent, "history", OPEN, first)
    assert calls == 2 and row["snapshot"]["errorCode"] == "INVALID_EVIDENCE"
    assert not row["snapshot"].get("answer")


@pytest.mark.parametrize(("intent", "message"), [("video", CLIP), ("report", REPORT), ("draft", DRAFT)])
@pytest.mark.parametrize("fault", ["missing_version", "no_duration", "wrong_id", "changed", "revoked"])
async def test_bad_source_or_revoked_scope(agent, monkeypatch, intent, message, fault):
    svc, p, fake = agent
    v = media(svc)
    source = await v.source(p, "1001")
    ctx = {"videoId": "1001", "sourceVersion": source["sourceVersion"]}
    if fault == "revoked":
        monkeypatch.setattr(svc.bridge, "allowed", AsyncMock(return_value=False))
    else:
        if fault == "changed":
            source["sourceVersion"] = "b" * 64
        elif fault == "no_duration":
            del source["durationMs"]
        elif fault == "wrong_id":
            source["videoId"] = 1002
        else:
            del source["sourceVersion"]
        monkeypatch.setattr(v, "source", AsyncMock(return_value=source))
    row = await ask(agent, intent, message, context=ctx)
    expected = {"revoked": "FORBIDDEN", "changed": "VIDEO_VERSION_CHANGED"}.get(fault, "INVALID_EVIDENCE")
    assert row["snapshot"]["errorCode"] == expected, row.get("planning")
    assert len(fake.prompts) == int(fault != "revoked")
    assert not fake.calls
    await no_output(agent)


@pytest.mark.parametrize(("intent", "message"), [("video", CLIP), ("report", REPORT), ("draft", DRAFT)])
async def test_wrong_clip_rejected_before_export_or_save(agent, monkeypatch, intent, message):
    original = video.analyze

    async def altered(*args, **kwargs):
        result = await original(*args, **kwargs)
        result["endMs"] += 1
        return result

    monkeypatch.setattr(video, "analyze", altered)
    export = AsyncMock()
    monkeypatch.setattr(audience, "export", export)
    row = await ask(agent, intent, message)
    assert row["snapshot"]["errorCode"] == "INVALID_EVIDENCE"
    assert not row["evidence"] and not row["snapshot"].get("answer")
    export.assert_not_awaited()
    svc, p, _ = agent
    assert not await svc.store.scan(p.owner, "creator_drafts")
    assert not await svc.store.scan(p.owner, "artifacts")


@pytest.mark.parametrize(
    ("intent", "message", "sources"),
    [
        ("feedback", "汇总视频1001昨天的评论，不要报告", ["COMMENT"]),
        ("report", "视频1001仅对昨天弹幕制作反馈报告", ["DANMAKU"]),
        ("report", REPORT, ["COMMENT", "DANMAKU"]),
        ("report", "制作视频1001观众反馈报告", ["COMMENT", "DANMAKU"]),
    ],
)
async def test_frozen_wall_clock_distinct_from_media(agent, intent, message, sources):
    svc, p, _ = agent
    row = await ask(agent, intent, message)
    facts = accepted(row, intent)["feedback"]
    job = await svc.store.get(p.owner, "feedback_jobs", row["snapshot"]["runId"])
    request = facts["request"]
    assert request == job["request"] == job["manifest"]["request"]
    assert request["sources"] == sources
    stamp = (
        datetime.fromisoformat(row["snapshot"]["createdAt"])
        .astimezone(SHANGHAI)
        .replace(tzinfo=None, microsecond=0)
    )
    start, end = (datetime.fromisoformat(request[k]) for k in ("start", "end"))
    assert end == (stamp.replace(hour=0, minute=0, second=0) if "昨天" in message else stamp)
    assert end - start == timedelta(days=1 if "昨天" in message else 7)
    assert all(request[k] in row["snapshot"]["answer"]["text"] for k in ("start", "end"))
    if message == REPORT:
        assert job["video_interval"] == [2000, 6000]
        assert job["video"]["sourceVersion"] == job["required_version"]
    else:
        assert "video" not in job and "video_interval" not in job
    if intent == "feedback":
        assert "artifactId" not in facts
    else:
        artifact = await svc.artifact(p, job["job_id"], job["artifact_id"])
        assert artifact["evidenceId"] == job["evidence_id"]
        assert all(request[k] in artifact["content"] for k in ("start", "end"))


async def test_history_rereads_the_exact_original_never_regenerates(agent, monkeypatch):
    svc, p, _ = agent
    source = await ask(agent, "report", TEXT)
    ref = accepted(source, "report")
    interposed = await ask(agent, "video", "描述视频1002第2秒到第6秒画面", source)
    export = AsyncMock()
    monkeypatch.setattr(audience, "export", export)
    row = await ask(agent, "history", "打开之前视频1001的评论反馈报告", interposed)
    page = accepted(row, "history")["lookup"]["data"]
    assert page["source_run_id"] == source["snapshot"]["runId"]
    assert page["source_evidence_id"] == ref["id"]
    assert page["artifact_id"] == ref["feedback"]["artifactId"]
    assert row["tools"][-2:] == ["read_report", "read_result"]
    assert (
        sum(len(bucket["items"]) for bucket in (await svc.store.scan(p.owner, "artifacts")).values())
        == len(await svc.store.scan(p.owner, "feedback_jobs"))
        == 1
    )
    export.assert_not_awaited()


@pytest.mark.parametrize("failure", ["version", "revoke", "receipt", "document", "source"])
async def test_history_fail_closed(agent, monkeypatch, failure):
    svc, p, fake = agent
    prior = await ask(agent, "report", REPORT)
    accepted(prior, "report")
    rid = prior["snapshot"]["runId"]
    if failure == "version":
        v = media(svc)
        source = await v.source(p, "1001")
        monkeypatch.setattr(v, "source", AsyncMock(return_value={**source, "sourceVersion": "b" * 64}))
    elif failure == "revoke":
        monkeypatch.setattr(svc.bridge, "allowed", AsyncMock(return_value=False))
    elif failure == "receipt":
        original = history.read_result

        async def wrong(*args, **kwargs):
            return {**(await original(*args, **kwargs)), "source_evidence_id": "ev_fake"}

        monkeypatch.setattr(history, "read_result", wrong)
    elif failure == "document":
        doc = await svc.store.get(p.owner, "artifacts", rid)
        doc["items"][0]["evidenceId"] = "ev_fake"
        await svc.store.put(p.owner, "artifacts", rid, doc)
    row = await ask(
        agent, "history", "打开刚才的评论反馈报告" if failure == "source" else "打开刚才的观众反馈报告", prior
    )
    assert row["snapshot"]["status"] in ("FAILED", "NEEDS_INPUT")
    if failure == "revoke":
        assert row["snapshot"]["errorCode"] == "FORBIDDEN" and len(fake.prompts) == 1
    assert not row["evidence"]
    assert len(await svc.store.scan(p.owner, "feedback_jobs")) == 1
    assert len(await svc.store.scan(p.owner, "artifacts")) == 1


@pytest.mark.parametrize(
    ("prompt", "kind", "count"),
    [
        ("给视频1001拟一条评论草稿", "COMMENT", 1),
        ("为视频1001第2秒到第6秒写10条评论草稿", "COMMENT", 10),
        ("为视频1001第2秒到第6秒写3条弹幕草稿", "DANMAKU", 3),
        (DRAFT, "DANMAKU", 2),
    ],
)
async def test_preview_only_with_current_evidence(agent, monkeypatch, prompt, kind, count):
    svc, p, fake = agent
    publish = AsyncMock(side_effect=AssertionError("preview is not a confirmation"))
    monkeypatch.setattr(svc.bridge, "publish", publish)
    row = await ask(agent, "draft", prompt)
    first = accepted(row, "draft")
    draft = await svc.store.get(p.owner, "creator_drafts", row["snapshot"]["runId"])
    assert not svc.allow_publish and draft["confirmed"] is draft["receipt"] is None
    assert draft["state"] == "DRAFT" and draft["kind"] == kind and len(draft["items"]) == count
    assert draft["basis"]["videoEvidenceId"] == first["id"]
    if "秒" not in prompt:
        assert draft["interval"] == [0, 1] and "首帧" in row["snapshot"]["answer"]["text"]
        assert first["videoContent"]["sampledAtMs"] == [0] and not first["videoContent"]["transcript"]
    else:
        assert draft["interval"] == [2000, 6000]
    if kind == "DANMAKU":
        assert all(2000 <= item["playbackMs"] < 6000 for item in draft["items"])
    if prompt == DRAFT:
        audience_receipt = row["evidence"][1]
        assert draft["basis"]["feedbackEvidenceId"] == audience_receipt["id"]
        topics = audience_receipt["feedback"]["topics"]
        assert len(draft["basis"]["itemTopics"]) == count
        assert set(draft["basis"]["itemTopics"].values()) <= {t["id"] for t in topics}
    else:
        assert not draft["basis"]["feedbackEvidenceId"]
    assert not any("publish" in name or "confirm" in name for name in fake.offered)
    publish.assert_not_awaited()


@pytest.mark.parametrize("attack", ["topic", "count", "end", "before", "evidence", "video_id"])
async def test_forged_draft_rejected_before_preview(agent, attack):
    fake = agent[2]
    items = [dict(text=f"预览 {i}", playback_ms=2000 + i, feedback_topic_id="T1") for i in range(2)]
    changed = {"items": items}
    if attack == "topic":
        items[0]["feedback_topic_id"] = "T999999"
    elif attack == "count":
        items.pop()
    elif attack == "end":
        items[0]["playback_ms"] = 6000
    elif attack == "before":
        items[0]["playback_ms"] = 1999
    elif attack == "evidence":
        changed = {"video_evidence_id": "ev_fake"}
    else:
        changed = {"video_id": 1002}
    fake.rewrite["prepare_danmaku_draft"] = changed
    row = await ask(agent, "draft", DRAFT)
    assert any(call == "prepare_danmaku_draft" for call, _ in fake.calls)
    assert row["snapshot"]["status"] == "FAILED" and not row["evidence"]
    await no_output(agent)


async def test_consent_preserves_snapshot_after_missing_vision(agent, monkeypatch):
    svc, p, fake = agent
    export = AsyncMock(wraps=audience.export)
    monkeypatch.setattr(audience, "export", export)
    monkeypatch.setattr(video, "analyze", AsyncMock(side_effect=AgentError("VIDEO_MODEL_UNAVAILABLE", 503)))
    row = await ask(agent, "report", REPORT)
    rid = row["snapshot"]["runId"]
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and row["meta"]["feedbackConsent"]["id"] == rid
    frozen = await svc.store.get(p.owner, "feedback_jobs", rid)
    assert frozen["phase"] == "NEEDS_INPUT" and "video" not in frozen and "artifact_id" not in frozen
    assert not row["evidence"]
    reply = await run(agent, "只看评论和弹幕", row, replyToRunId=rid)
    assert reply["snapshot"]["status"] == "SUCCEEDED"
    assert reply["planning"]["mode"] == "host_fallback" and len(fake.prompts) == 1
    assert reply["evidence"][0]["feedback"]["request"] == frozen["request"]
    assert export.await_count == 1


@pytest.mark.parametrize("cancel", [False, True])
async def test_snapshot_wait_renewal_or_cancellation(agent, monkeypatch, cancel):
    svc, p, fake = agent
    fake.plan = payload("report")
    original = audience.prepare_snapshot
    export = AsyncMock(wraps=audience.export)
    monkeypatch.setattr(audience, "export", export)
    started, release = asyncio.Event(), asyncio.Event()

    async def expire(*args):
        await original(*args)
        started.set()
        await release.wait()
        raise AgentError("UNAUTHORIZED", 401)

    monkeypatch.setattr(audience, "prepare_snapshot", expire)
    rid = (await svc.create(p, dict(message=REPORT), None))["runId"]
    worker = svc.inflight[rid]
    await asyncio.wait_for(started.wait(), 10)
    try:
        assert (await svc.owned(p, rid))["status"] == "WAITING_OPERATION"
        frozen = await svc.store.get(p.owner, "feedback_jobs", rid)
        assert frozen["manifest"] and frozen["video_interval"] == [2000, 6000]
        if cancel:
            await svc.ledger.stop(p.owner, rid, cancel=True)
    finally:
        release.set()
    await worker
    monkeypatch.setattr(audience, "prepare_snapshot", original)
    if cancel:
        row = await settled(svc, p, rid)
        assert row["snapshot"]["status"] == "CANCELLED"
        assert not row["evidence"] and not await svc.store.scan(p.owner, "artifacts")
    else:
        row = await svc.record(p, rid)
        assert row["phase"] == "waiting_auth" and row["authGeneration"] == 1
        assert (await svc.resume(p, rid))["status"] == "RESUMED"
        row = await settled(svc, p, rid)
        accepted(row, "report")
        final = await svc.store.get(p.owner, "feedback_jobs", rid)
        assert final["phase"] == "READY" and final["manifest"] == frozen["manifest"]
        assert final["video"] == frozen["video"] and final["request"] == frozen["request"]
    with pytest.raises(AgentError):
        await svc.resume(p, rid)
    assert len(fake.prompts) == 1 and export.await_count == 1


@pytest.mark.parametrize(
    ("intent", "message"), [("video_report", CLIP + "生成视频内容报告"), ("draft", DRAFT)]
)
@pytest.mark.parametrize("drift", [None, "legacy", "autonomous-v1", "autonomous-v2"])
async def test_restart_never_replays_a_paid_creation(tmp_path, fake, intent, message, drift):
    conf = config(database=f"sqlite+aiosqlite:///{tmp_path}/runs.db")
    fake.plan = payload(intent)
    async with opened(fake, conf) as (svc, p, _):
        rid = await interrupt(svc, p, {"message": message})
        if drift in {"autonomous-v1", "autonomous-v2"}:
            await svc.ledger.update_active(
                p.owner,
                rid,
                lambda row: row["snapshot"]["executionPolicy"].update(
                    semanticsVersion=f"echovideo-python-v9-{drift}"
                ),
            )
        calls = len(fake.calls)
        assert calls >= 3
    async with opened(fake, replace(conf, autonomous=drift != "legacy")) as (svc, p, _):
        row = await settled(svc, p, rid)
        if drift:
            assert row["snapshot"]["errorCode"] == "EXECUTION_POLICY_CHANGED"
        else:
            accepted(row, intent)
        assert len(fake.prompts) == 1 and len(fake.calls) == calls


async def test_unselected_compound_cannot_start_any_creator_work(agent):
    agent[2].plan = payload("report", "draft")
    row = await run(agent, REPORT + "，然后生成两条评论草稿。")
    assert row["planning"]["mode"] == "compound" and row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not agent[2].calls
    await no_output(agent)
