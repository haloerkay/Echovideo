"""History must open the right delivered report, never generate a substitute."""

import pytest
from test_guard_planning_v7 import demo as demo
from test_guided_v8 import guided as guided
from test_guided_v8 import propose
from test_native_tools import env as env

from echoagent.contracts import AgentError

COMMENTS = "给视频1001生成昨天的评论反馈报告"
VIDEO = "给视频1001生成第2秒到第6秒的视频内容报告"


async def test_video_history_returns_delivered_html_and_evidence_in_mixed_session(demo):
    run, svc, p = demo
    comments = await run(COMMENTS)
    sid = comments["snapshot"]["sessionId"]
    source = await run(VIDEO, sessionId=sid)
    rid = source["snapshot"]["runId"]
    [artifact] = [e["data"] for e in source["events"] if e["type"] == "ARTIFACT_READY"]
    opened = await run("查看上次视频内容报告", sessionId=sid)
    assert opened["snapshot"]["status"] == "SUCCEEDED"
    assert artifact["url"] in opened["snapshot"]["answer"]["text"]
    assert opened["tools"] == ["read_report"]
    page = opened["evidence"][0]["lookup"]["data"]
    assert page["source_run_id"] == rid
    assert page["source_evidence_id"] == source["evidence"][0]["id"]
    assert page["artifact_id"] == artifact["artifact_id"]
    assert page["historical"] and page["freshness"] == "SOURCE_SNAPSHOT_ONLY"
    assert page["request"] == {"videoId": 1001, "startMs": 2000, "endMs": 6000}
    assert "视频内容报告" in (await svc.artifact(p, rid, page["artifact_id"]))["content"]


async def test_generic_latest_is_ordered_across_kinds_and_still_honors_explicit_target(demo):
    run, _, _ = demo
    comments = await run(COMMENTS)
    sid = comments["snapshot"]["sessionId"]
    source = await run(VIDEO, sessionId=sid)
    generic = await run("查看上次报告", sessionId=sid)
    assert generic["evidence"][0]["lookup"]["data"]["source_run_id"] == source["snapshot"]["runId"]
    latest = await run(VIDEO.replace("1001", "1002"), sessionId=sid)
    assert latest["snapshot"]["status"] == "SUCCEEDED"
    feedback = await run("查看上次反馈报告的第一个主题", sessionId=sid)
    assert feedback["evidence"][0]["lookup"]["data"]["source_run_id"] == comments["snapshot"]["runId"]
    first = await run("查看视频1001上次报告", sessionId=sid)
    assert first["evidence"][0]["lookup"]["data"]["source_run_id"] == source["snapshot"]["runId"]
    recent = await run("查看上次报告", sessionId=sid)
    assert recent["evidence"][0]["lookup"]["data"]["source_run_id"] == latest["snapshot"]["runId"]


async def test_playback_constraint_does_not_open_newer_report_for_other_interval(demo):
    run, _, _ = demo
    first = await run(VIDEO)
    sid = first["snapshot"]["sessionId"]
    second = await run(VIDEO.replace("第2秒到第6秒", "第8秒到第12秒"), sessionId=sid)
    assert second["snapshot"]["status"] == "SUCCEEDED"
    scoped = await run("查看上次第2秒到第6秒的视频内容报告", sessionId=sid)
    assert scoped["evidence"][0]["lookup"]["data"]["source_run_id"] == first["snapshot"]["runId"]
    for text in (
        "查看上次8到10秒的视频内容报告",
        "查看上次第3秒的视频内容报告",
        "查看上次视频内容报告的第一个主题",
    ):
        missing = await run(text, sessionId=sid)
        assert missing["snapshot"]["status"] == "NEEDS_INPUT" and not missing["evidence"]


async def test_video_report_cannot_be_substituted_across_session_kind_or_page(demo):
    run, _, _ = demo
    video = await run(VIDEO)
    comments = await run(COMMENTS)
    for session, text, page in [
        (comments, "查看上次视频内容报告", "1001"),
        (comments, "回读上次视频内容的报告", "1001"),
        (comments, "查看上次视频内容分析结果", "1001"),
        (video, "查看上次反馈报告", "1001"),
        (video, "查看上次报告", "1002"),
    ]:
        row = await run(text, sessionId=session["snapshot"]["sessionId"], context={"videoId": page})
        assert row["snapshot"]["status"] == "NEEDS_INPUT" and not row["evidence"]


async def test_guided_video_history_is_a_local_read_and_stays_subject_to_authorization(guided, monkeypatch):
    run, svc, p, seen = guided
    feedback = await run("给视频1001生成观众反馈报告", propose, propose)
    sid = feedback["snapshot"]["sessionId"]
    source = await run(VIDEO, propose, propose, propose, sessionId=sid)
    assert source["snapshot"]["status"] == "SUCCEEDED"
    before = len(seen)
    opened = await run("查看上次视频内容报告", sessionId=sid)
    assert opened["evidence"][0]["lookup"]["data"]["source_run_id"] == source["snapshot"]["runId"]
    assert opened["tools"] == ["read_report"] and len(seen) == before
    stale = await run("查看上次报告", sessionId=sid, context={"videoId": "1001", "sourceVersion": "0" * 64})
    assert stale["snapshot"]["errorCode"] == "VIDEO_VERSION_CHANGED" and not stale["evidence"]

    async def deny(*args, **kwargs):
        raise AgentError("FORBIDDEN", 403)

    monkeypatch.setattr(svc.bridge, "require", deny)
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await svc.owned(p, opened["snapshot"]["runId"])
    denied = await run("查看上次报告", sessionId=sid)
    assert denied["snapshot"]["errorCode"] == "FORBIDDEN" and not denied["evidence"]
    assert len(seen) == before
