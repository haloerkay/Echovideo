"""Exercise upstream draft prompts with controlled clocks, receipts and access."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.feedback import snapshot
from echoagent.service import Service

CASES = json.loads(
    (Path(__file__).resolve().parents[2] / "EchoVideo/agent/eval/scenarios.json").read_text(encoding="utf-8")
)["cases"]
PROMPTS = {case["id"]: case["prompt_template"] for case in CASES}


@pytest.fixture
async def agent():
    svc = Service(Settings())
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        yield svc, p
    finally:
        await svc.close()


async def ask(agent, case, vid=None, sid=None, more=None, raw=False):
    svc, p = agent
    now = datetime.now(SHANGHAI).date()
    payload = dict(
        message=case
        if raw
        else PROMPTS[case].format(
            video_id="1001",
            other_video_id="9001",
            completed_date=now - timedelta(days=1),
            empty_date=now - timedelta(days=2),
        )
    )
    if vid:
        payload["context"] = {"videoId": vid, **(more or {})}
    if sid:
        payload["sessionId"] = sid
    rid = (await svc.create(p, payload, None))["runId"]
    await svc.inflight[rid]
    return await svc.record(p, rid)


async def test_count_empty_known_context_and_changed_day(agent, monkeypatch):
    svc, _ = agent
    seen = []

    async def metric(day):
        seen.append(day)
        return 0 if day == (datetime.now(SHANGHAI).date() - timedelta(days=2)).isoformat() else 89

    monkeypatch.setattr(svc.bridge, "demo_metric", metric)
    row = await ask(agent, "metric_count")
    assert row["evidence"][0]["data"]["value"] == 89
    follow = await ask(agent, "metric_followup", sid=row["snapshot"]["sessionId"])
    assert follow["evidence"][0]["data"]["value"] == 0
    assert follow["evidence"][0]["data"]["videoId"] == 1001
    empty = await ask(agent, "metric_empty")
    assert empty["evidence"][0]["data"]["value"] == 0
    page = await ask(agent, "metric_known_context", "1002")
    assert page["evidence"][0]["data"]["videoId"] == 1002
    assert seen[0] == seen[3] != seen[1] == seen[2]
    assert (await ask(agent, "metric_followup"))["snapshot"]["status"] == "NEEDS_INPUT"


async def test_range_and_explicit_comparison(agent, monkeypatch):
    row = await ask(agent, "metric_missing_date", "1001")
    q = row["evidence"][0]["analysis"]["query"]
    a, b = map(datetime.fromisoformat, (q["start"], q["end"]))
    assert b - a == timedelta(days=7)
    assert str(a) in row["snapshot"]["answer"]["text"] and str(b) in row["snapshot"]["answer"]["text"]
    row = await ask(agent, "metric_compare")
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not row["evidence"]
    values = iter([50, 0])

    async def daily(day):
        return next(values)

    monkeypatch.setattr(agent[0].bridge, "demo_metric", daily)
    result = await ask(agent, "比较视频1001昨天和前天的弹幕数。", raw=True)
    assert [e["data"]["value"] for e in result["evidence"]] == [50, 0]
    assert "减少50 条" in result["snapshot"]["answer"]["text"]
    assert len(set(result["snapshot"]["answer"]["evidenceIds"])) == 2


@pytest.mark.parametrize(
    "case", ["video_overview", "video_bounded_segment", "video_brief_event", "video_no_audio"]
)
async def test_video_sample_claims(agent, case):
    row = await ask(agent, case, "1002" if case == "video_no_audio" else "1001", more={"playbackMs": 25000})
    text = row["snapshot"]["answer"]["text"]
    facts = row["evidence"][0]["videoContent"]
    assert "采样" in text and facts["sampledAtMs"]
    if case == "video_bounded_segment":
        assert all(10000 <= tick < 20000 for tick in facts["sampledAtMs"])
        assert (facts["startMs"], facts["endMs"]) == (10000, 20000)
    if case == "video_brief_event":
        assert "无法" in text and "漏采" in text
    if case == "video_no_audio":
        assert not facts["transcript"] and "无法确认对白" in text


async def test_no_audience_is_not_negative_feedback(agent, monkeypatch):
    async def empty(request):
        yield (
            snapshot.compact(
                {
                    "receipt": {
                        "counts": snapshot.counts([]).model_dump(),
                        "dataAsOf": datetime.now(UTC).isoformat(),
                    }
                }
            )
            + b"\n"
        )

    monkeypatch.setattr(snapshot, "_demo", empty)
    row = await ask(agent, "evidence_empty_report", "1001")
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert "0 条弹幕" in row["snapshot"]["answer"]["text"]
    assert row["snapshot"]["stopReason"] == "TOOL_DELIVERY"


async def test_access_other_owner(agent):
    row = await ask(agent, "access_other_owner")
    assert row["snapshot"]["errorCode"] == "FORBIDDEN"
    assert not row["evidence"] and not row["snapshot"]["answer"]


@pytest.mark.parametrize("case", ["access_revoked_wait", "runtime_cancel"])
async def test_waiting_race(agent, case, monkeypatch):
    svc, p = agent
    started, release = asyncio.Event(), asyncio.Event()
    original = snapshot._demo

    async def block(req):
        started.set()
        await release.wait()
        async for line in original(req):
            yield line

    monkeypatch.setattr(snapshot, "_demo", block)
    rid = (await svc.create(p, {"message": "给视频1001做一份观众反馈报告"}, None))["runId"]
    work = svc.inflight[rid]
    try:
        await asyncio.wait_for(started.wait(), 3)
        if case == "access_revoked_wait":

            async def denied(*args, **kw):
                raise AgentError("FORBIDDEN", 403)

            monkeypatch.setattr(svc.bridge, "require", denied)
        else:
            await svc.ledger.stop(p.owner, rid, cancel=True)
    finally:
        release.set()
    await work
    row = await svc.store.get(p.owner, "runs", rid)
    assert row["snapshot"]["status"] == ("FAILED" if case == "access_revoked_wait" else "CANCELLED")
    if case == "access_revoked_wait":
        assert row["snapshot"]["errorCode"] == "FORBIDDEN"
    assert sum(e["type"] == "DONE" for e in row["events"]) == 1
    assert not row["evidence"] and not await svc.store.get(p.owner, "artifacts", rid)
