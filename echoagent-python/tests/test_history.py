from dataclasses import replace
from datetime import date

import pytest

from echoagent import history
from echoagent.config import Settings
from echoagent.contracts import AgentError, Task
from echoagent.service import Service


@pytest.fixture
async def svc():
    service = Service(Settings())
    await service.start()
    try:
        yield service
    finally:
        await service.close()


async def completed(svc, p, text, sid=None):
    body = {"message": text}
    if sid:
        body["sessionId"] = sid
    snap = await svc.create(p, body, None)
    await svc.inflight[snap["runId"]]
    return await svc.record(p, snap["runId"])


def _current(p, row, message):
    snap = row["snapshot"]
    return Task(snap["runId"], snap["sessionId"], p, message, {}, date.today())


async def test_window_floor_keyword_and_exclusive_cursor(svc):
    p = await svc.bridge.principal("demo")
    initial = await completed(svc, p, "NEEDLE " + "🦆" * 900)
    sid = initial["snapshot"]["sessionId"]
    await completed(svc, p, "needle two", sid)
    await completed(svc, p, "needle three", sid)
    current = await completed(svc, p, "needle current", sid)
    task = _current(p, current, "查聊天历史")
    first = await history.read_history(svc, task, query="needle", limit=2)
    assert [m["sequence"] for m in first["messages"]] == [3, 5]
    assert first["more_available"] and first["next_before"] == 3
    older = await history.read_history(svc, task, query="needle", before=first["next_before"])
    assert len(older["messages"]) == 1 and older["messages"][0]["truncated"]
    assert older["messages"][0]["text"] == "NEEDLE " + "🦆" * 796
    hidden = await history.read_history(svc, task, query="needle", floor=4)
    assert [m["sequence"] for m in hidden["messages"]] == [5]
    with pytest.raises(AgentError, match="INVALID_CURSOR"):
        await history.read_history(svc, task, before=0)
    with pytest.raises(AgentError, match="INVALID_ARGUMENTS"):
        await history.read_history(svc, task, limit=11)
    with pytest.raises(AgentError, match="SESSION_NOT_FOUND"):
        await history.read_history(svc, replace(task, principal=await svc.bridge.principal("other")))


async def test_report_sections_reauthorize_and_preserve_member_links(svc, monkeypatch):
    p = await svc.bridge.principal("demo")
    report = await completed(svc, p, "给视频1001生成观众反馈报告")
    rid = report["snapshot"]["runId"]
    eid = report["evidence"][0]["id"]
    aid = report["evidence"][0]["feedback"]["artifactId"]
    current = await completed(svc, p, "你能做什么", report["snapshot"]["sessionId"])
    task = _current(p, current, "回读上次报告的第一个主题")
    page = await history.read_report(svc, task, rid, aid, section="topics", limit=1)
    assert page["freshness"] == "SOURCE_SNAPSHOT_ONLY" and page["source_evidence_id"] == eid
    topic = page["content"]["items"][0]["id"]
    assert page["content"]["next_offset"] == 1
    origins = await history.read_result(
        svc, task, rid, eid, artifact_id=aid, section="originals", topic_id=topic
    )
    ref = origins["content"]["items"][0]
    quote = await history.read_result(
        svc,
        task,
        rid,
        eid,
        artifact_id=aid,
        section="original_text",
        topic_id=topic,
        original_id=ref["id"],
        offset=1,
        limit=2,
    )
    assert quote["content"]["text"] == ref["text"][1:3]
    with pytest.raises(AgentError, match="RESULT_NOT_FOUND"):
        await history.read_result(
            svc,
            task,
            rid,
            eid,
            artifact_id=aid,
            section="original_text",
            topic_id="T999",
            original_id=ref["id"],
        )
    with pytest.raises(AgentError, match="TASK_CONSTRAINT_VIOLATION"):
        await history.read_report(svc, replace(task, context={"videoId": "1002"}), rid, aid)
    with pytest.raises(AgentError, match="RESULT_NOT_FOUND"):
        await history.read_result(svc, task, rid, "other", artifact_id=aid)
    out = await history.execute(svc, task)
    assert out.tools == ["read_report"] and out.meta["videoId"] == "1001" and topic in out.text
    chat = await history.execute(svc, replace(task, message="查看聊天记录 反馈报告"))
    assert chat.meta["historyAccess"] == [{"videoId": "1001", "readable": False}]

    async def revoked(*args, **kwargs):
        raise AgentError("FORBIDDEN", 403)

    monkeypatch.setattr(svc.bridge, "require", revoked)
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await history.read_report(svc, task, rid, aid)
    chat = await history.read_history(svc, task, query="反馈报告")
    assert not chat["messages"]


async def test_result_read_is_bound_to_same_session_and_finished_job(svc):
    p = await svc.bridge.principal("demo")
    quick = await completed(svc, p, "分析视频1001的观众反馈")
    rid = quick["snapshot"]["runId"]
    eid = quick["evidence"][0]["id"]
    current = await completed(svc, p, "你能做什么", quick["snapshot"]["sessionId"])
    task = _current(p, current, "回读上次分析结果")
    out = await history.execute(svc, task)
    assert out.tools == ["read_result"] and out.evidence[0]["feedback"]["source_run_id"] == rid
    other = await completed(svc, p, "你能做什么")
    with pytest.raises(AgentError, match="RESULT_NOT_FOUND"):
        await history.read_result(svc, _current(p, other, "回读上次分析结果"), rid, eid)
    with pytest.raises(AgentError, match="RESULT_NOT_FOUND"):
        await history.read_result(svc, task, task.run_id, eid)
    job = await svc.store.get(p.owner, "feedback_jobs", rid)
    job["request"]["start"] = "2024-12-01T00:00:00"
    await svc.store.put(p.owner, "feedback_jobs", rid, job)
    with pytest.raises(AgentError, match="RESULT_NOT_FOUND"):
        await history.read_result(svc, task, rid, eid)


def test_intents_leave_metric_and_keyword_search_alone():
    for text in ["查看上次报告", "回读上一轮报告的第一个主题", "查聊天历史", "搜索聊天记录 例子"]:
        assert history.matches(text)
    for text in ["刚才查的是哪个视频，一共多少条", "搜索上次报告中提到的字幕", "那前天呢"]:
        assert not history.matches(text)


async def test_main_graph_reloads_video_grants_for_derived_chat(svc, monkeypatch):
    from echoagent import video

    p = await svc.bridge.principal("demo")
    row = await completed(svc, p, "分析视频1001的画面")
    sid = row["snapshot"]["sessionId"]
    history_row = await completed(svc, p, "查聊天历史 采样", sid)
    assert history_row["tools"] == ["read_history"]
    inherited = history_row["meta"]["historyAccess"][0]
    assert inherited["readable"] and inherited["videoEvidence"] == row["meta"]["videoEvidence"]

    async def changed(svc, p, evidence):
        raise AgentError("VIDEO_VERSION_CHANGED", 409)

    monkeypatch.setattr(video, "recheck", changed)
    with pytest.raises(AgentError, match="VIDEO_VERSION_CHANGED"):
        await svc.owned(p, history_row["snapshot"]["runId"])
