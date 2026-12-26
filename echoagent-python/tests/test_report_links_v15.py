"""Resolve only the requested report, never follow a pasted URL or regenerate."""

from dataclasses import replace
from uuid import uuid4

import pytest
from test_guard_planning_v7 import demo as demo
from test_history import _current
from test_phase1_reports import VIDEO
from test_phase3_reports import BULLETS, COMMENTS, absent, opened

from echoagent import history
from echoagent.contracts import AgentError


def path(row):
    return next(e["data"]["url"] for e in row["events"] if e["type"] == "ARTIFACT_READY")


@pytest.fixture
async def reports(demo):
    run, svc, p = demo
    first = await run(COMMENTS)
    sid = first["snapshot"]["sessionId"]

    async def ask(message, **kw):
        return await run(message, sessionId=sid, **kw)

    last = await ask(BULLETS)
    return ask, first, last, svc, p


async def test_link_is_exact_not_the_most_recent_or_limited_to_discovery_window(reports, monkeypatch):
    ask, first, last, svc, p = reports
    monkeypatch.setattr(history, "_WINDOW", 1)
    jobs = await svc.store.scan(p.owner, "feedback_jobs")
    uri = path(first)
    for msg in (
        uri,
        f"查看这份报告 {uri}/json",
        f"打开[查看 HTML 报告]({uri})",
        f"回读 {uri} 的第一个主题",
        f"打开{uri}，只看评论",
    ):
        result = await ask(msg)
        opened(result, first)
        assert uri in result["snapshot"]["answer"]["text"]
        assert result["snapshot"]["totalModelCalls"] == 0
    opened(await ask(path(last)), last)
    assert jobs == await svc.store.scan(p.owner, "feedback_jobs")


async def test_pinned_search_keeps_the_original_snapshot(reports):
    ask, first, _, svc, p = reports
    row = await ask(f"在 {path(first)} 搜索“字幕”")
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert row["tools"] == ["read_report", "search_feedback"]
    assert row["evidence"][0]["feedback"]["source_run_id"] == first["snapshot"]["runId"]
    assert await svc.store.get(p.owner, "feedback_jobs", row["snapshot"]["runId"]) is None


async def test_foreign_malformed_ambiguous_and_conflicting_paths_fail_closed(reports):
    ask, first, last, svc, p = reports
    uri = path(first)
    before = await svc.store.scan(p.owner, "feedback_jobs")
    for wrong in (
        "https://other.example" + uri,
        "//other.example" + uri,
        uri + "?x=1",
        uri + "#other",
        uri + "/more",
        uri + "x",
        uri[:-1],
        uri + " " + path(last),
        f"“{uri}”",
        uri.replace(first["snapshot"]["runId"], str(uuid4())),
        uri.split("rp_")[0] + path(last).split("/")[-1],
        "查看弹幕反馈报告 " + uri,
        "查看前天的报告 " + uri,
        "写一条评论草稿 " + uri,
    ):
        absent(await ask("打开上次报告 " + wrong))
    absent(await ask(uri, context={"videoId": "1002"}))
    assert await svc.store.scan(p.owner, "feedback_jobs") == before
    assert not await svc.store.scan(p.owner, "creator_drafts")


async def test_link_must_belong_to_session_and_cannot_be_rebound_by_tool(demo):
    run, svc, p = demo
    a, b = await run(COMMENTS), await run(BULLETS)
    absent(await run(path(a), sessionId=b["snapshot"]["sessionId"]))
    other = await run(BULLETS, sessionId=a["snapshot"]["sessionId"])
    current = await run(path(a), sessionId=a["snapshot"]["sessionId"])
    task = _current(p, current, path(a))
    fact = other["evidence"][0]["feedback"]
    with pytest.raises(AgentError, match="TASK_CONSTRAINT_VIOLATION"):
        await history.read_report(svc, task, fact["jobId"], fact["artifactId"])
    with pytest.raises(AgentError, match="SESSION_NOT_FOUND"):
        await history.execute(svc, replace(task, principal=await svc.bridge.principal("other")))


async def test_video_and_receipt_version_are_reauthorized_even_for_a_pasted_path(demo):
    run, svc, p = demo
    source = await run(VIDEO)
    sid = source["snapshot"]["sessionId"]
    await run(COMMENTS, sessionId=sid)
    uri = path(source)
    opened(await run(uri, sessionId=sid), source)
    absent(await run(uri + "/json", sessionId=sid))
    absent(await run(f"看第3秒到第7秒的内容报告 {uri}", sessionId=sid))
    stale = await run(uri, sessionId=sid, context={"videoId": "1001", "sourceVersion": "0" * 64})
    assert stale["snapshot"]["errorCode"] == "VIDEO_VERSION_CHANGED" and not stale["evidence"]
    event = next(e for e in source["events"] if e["type"] == "ARTIFACT_READY")
    event["data"]["url"] = uri + "/moved"
    await svc.store.put(p.owner, "runs", source["snapshot"]["runId"], source)
    bad = await run(uri, sessionId=sid)
    assert bad["snapshot"]["errorCode"] == "RESULT_NOT_FOUND" and not bad["evidence"]
