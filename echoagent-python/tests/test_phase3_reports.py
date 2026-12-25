"""A4. Select the delivered report, not just the last analysis of a given video."""

from copy import deepcopy

import pytest
from test_guard_planning_v7 import demo as demo
from test_guided_v8 import guided as guided
from test_guided_v8 import propose, step
from test_history import _current
from test_native_tools import env as env
from test_phase1_reports import VIDEO

from echoagent import history
from echoagent.contracts import AgentError
from echoagent.feedback.stores import JOBS

COMMENTS = "给视频1001生成昨天的评论反馈报告，只看评论"
OLDER = COMMENTS.replace("昨天", "前天")
BULLETS = "给视频1001生成昨天的弹幕反馈报告，只看弹幕"
MIXED = "给视频1001生成昨天的观众反馈报告"


def opened(row, source):
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert not any(e["type"] == "ARTIFACT_READY" for e in row["events"])
    assert set(row["tools"]) <= {"read_skill", "read_report", "read_result"}
    [link] = row["evidence"]
    page = link["lookup"]["data"]
    [item] = [e["data"] for e in source["events"] if e["type"] == "ARTIFACT_READY"]
    [proof] = source["evidence"]
    assert page["historical"] and page["freshness"] == "SOURCE_SNAPSHOT_ONLY"
    assert page["source_run_id"] == source["snapshot"]["runId"] == proof["runId"]
    assert page["source_evidence_id"] == proof["id"]
    assert page["artifact_id"] == item["artifact_id"]
    if "feedback" in proof:
        assert page["request"] == proof["feedback"]["request"]
        assert page["data_as_of"] == proof["feedback"]["dataAsOf"]
    else:
        facts = proof["videoContent"]
        assert page["sourceVersion"] == facts["sourceVersion"]
        assert page["request"] == {k: facts[k] for k in ("videoId", "startMs", "endMs")}


def absent(row):
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["tools"] and not row["evidence"] and not row["snapshot"].get("answer")
    assert not any(e["type"] == "ARTIFACT_READY" for e in row["events"])


@pytest.fixture
async def reports(demo):
    run, svc, p = demo
    first = await run(COMMENTS)
    sid = first["snapshot"]["sessionId"]

    async def ask(text):
        return await run(text, sessionId=sid)

    video = await ask(VIDEO)
    older = await ask(OLDER)
    bullets = await ask(BULLETS)
    for row in (first, video, older, bullets):
        assert row["snapshot"]["status"] == "SUCCEEDED"
    return ask, (first, video, older, bullets), svc, p


async def test_mixed_kinds_sources_and_dates_reopen_the_correct_snapshot(reports):
    ask, (first, video, older, bullets), svc, p = reports
    originals = deepcopy(await svc.store.scan(p.owner, "artifacts"))
    for text, source in [
        ("查看上次视频内容报告", video),
        ("查看上次只看画面的视频内容报告", video),
        ("查看上次只看评论的反馈报告", older),
        ("查看上次昨天的评论反馈报告", first),
        ("查看上次仅弹幕的反馈报告", bullets),
        ("查看上次前天的反馈报告", older),
        ("查看上次反馈报告", bullets),
        ("查看上次报告", bullets),
    ]:
        opened(await ask(text), source)
    after = await svc.store.scan(p.owner, "artifacts")
    assert {rid: doc for rid, doc in after.items() if doc["items"]} == originals


async def test_missing_and_contradictory_filters_do_not_substitute_a_report(reports):
    ask, _, _, _ = reports
    for text in (
        "查看上次前天的弹幕反馈报告",
        "查看上次评论和弹幕的反馈报告",
        "查看上次昨天上午的评论反馈报告",
        "查看上次昨天生成的评论反馈报告",
        "查看上次只看评论的反馈报告，不要看评论",
        "查看上次第3秒到第7秒的视频内容报告",
    ):
        absent(await ask(text))


async def test_only_comments_excludes_newer_mixed_report(reports):
    ask, (_, _, older, _), _, _ = reports
    both = await ask(MIXED)
    opened(await ask("查看上次仅评论反馈报告"), older)
    opened(await ask("查看上次评论和弹幕的反馈报告"), both)


async def test_visual_feedback_requires_original_interval_and_version(demo):
    run, svc, p = demo
    original = await run("给视频1001结合第2秒到第6秒的画面生成昨天的观众反馈报告")
    sid = original["snapshot"]["sessionId"]
    plain = await run(MIXED, sessionId=sid)
    text = "查看上次结合第2秒到第6秒的画面的反馈报告"
    opened(await run(text, sessionId=sid), original)
    opened(await run("查看上次不看画面的反馈报告", sessionId=sid), plain)
    absent(await run("查看上次结合第3秒到第7秒的画面的反馈报告", sessionId=sid))
    stale = await run(text, sessionId=sid, context={"videoId": "1001", "sourceVersion": "0" * 64})
    assert stale["snapshot"]["errorCode"] == "VIDEO_VERSION_CHANGED" and not stale["evidence"]
    rid = original["snapshot"]["runId"]
    job = await svc.store.get(p.owner, JOBS, rid)
    job["report"]["videoDetails"]["startMs"] = 3000
    await svc.store.put(p.owner, JOBS, rid, job)
    damaged = await run(text, sessionId=sid)
    assert damaged["snapshot"]["errorCode"] == "RESULT_NOT_FOUND" and not damaged["evidence"]


async def test_no_fallback_when_the_matching_receipt_is_broken(reports):
    ask, (_, _, older, _), svc, p = reports
    rid = older["snapshot"]["runId"]
    job = await svc.store.get(p.owner, JOBS, rid)
    job["evidence_id"] = "wrong"
    await svc.store.put(p.owner, JOBS, rid, job)
    row = await ask("查看上次仅评论反馈报告")
    assert row["snapshot"]["errorCode"] == "RESULT_NOT_FOUND" and not row["evidence"]


async def test_guided_history_binds_the_requested_report_before_calling_tools(guided):
    run, _, _, seen = guided
    first = await run("给视频1001生成昨天的评论反馈报告", propose, propose, propose)
    sid = first["snapshot"]["sessionId"]
    later = await run(MIXED, propose, propose, sessionId=sid)
    assert later["snapshot"]["status"] == first["snapshot"]["status"] == "SUCCEEDED"
    row = await run("查看上次仅评论反馈报告的第一个主题", propose, propose, sessionId=sid)
    opened(row, first)
    assert step(seen[-2])[1]["run_id"] == first["snapshot"]["runId"]
    row = await run("在上次报告里搜索“前天的弹幕”", propose, propose, sessionId=sid)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert step(seen[-2])[1]["run_id"] == later["snapshot"]["runId"]
    assert step(seen[-1])[1]["query"] == "前天的弹幕"
    calls = len(seen)
    absent(await run("查看上次前天的弹幕反馈报告", sessionId=sid))
    assert len(seen) == calls


async def test_recheck_filters_at_read_even_with_valid_ids_for_a_different_report(reports):
    ask, (_, _, _, other), svc, p = reports
    question = "查看上次仅评论反馈报告"
    task = _current(p, await ask(question), question)
    facts = other["evidence"][0]["feedback"]
    with pytest.raises(AgentError, match="TASK_CONSTRAINT_VIOLATION"):
        await history.read_report(svc, task, facts["jobId"], facts["artifactId"])


@pytest.mark.parametrize("index,question", [(0, "查看上次昨天的评论反馈报告"), (1, "查看上次视频内容报告")])
async def test_mismatched_delivery_event_cannot_point_at_another_report(reports, index, question):
    ask, sources, svc, p = reports
    source = sources[index]
    event = next(e["data"] for e in source["events"] if e["type"] == "ARTIFACT_READY")
    event["url"] = next(e["data"]["url"] for e in sources[-1]["events"] if e["type"] == "ARTIFACT_READY")
    await svc.store.put(p.owner, "runs", source["snapshot"]["runId"], source)
    row = await ask(question)
    assert row["snapshot"]["errorCode"] == "RESULT_NOT_FOUND" and not row["evidence"]


async def test_revoked_report_read_fails_closed_for_existing_history(reports, monkeypatch):
    ask, (first, _, _, _), svc, p = reports
    row = await ask("查看上次昨天的评论反馈报告")
    opened(row, first)

    async def deny(*args, **kwargs):
        raise AgentError("FORBIDDEN", 403)

    monkeypatch.setattr(svc.bridge, "require", deny)
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await svc.record(p, row["snapshot"]["runId"])
    rejected = await ask("查看上次昨天的评论反馈报告")
    assert rejected["snapshot"]["errorCode"] == "FORBIDDEN" and not rejected["evidence"]
