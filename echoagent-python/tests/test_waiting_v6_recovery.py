"""Crash the waiting worker at durable boundaries. No external provider or website is used."""

import asyncio
import json
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from test_feedback_workflow import LIVE, Bridge, client, run
from test_native_tools import call, skill

from echoagent import native_feedback
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.feedback import workflow
from echoagent.feedback.stores import JOBS, persist


def database(tmp_path):
    return f"sqlite+aiosqlite:///{tmp_path}/waiting.db"


@pytest.mark.parametrize(
    "cut", ["before_operation", "planner_pending", "planner_paid", "analysis_paid", "job_changed"]
)
async def test_native_crash_only_continues_acknowledged_work(tmp_path, monkeypatch, cut):
    config = Settings(
        database=database(tmp_path),
        model_first=True,
        model_name="offline",
        model_url="https://planner.invalid",
        model_token="never-store-this-key",
    )
    seen = []
    stopped = asyncio.Event()

    async def halt():
        stopped.set()
        await asyncio.Event().wait()

    async def provider(request):
        payload = json.loads(request.content)
        if "tools" in payload:
            proposal = [skill("audience-report"), call("analyze_feedback")][len(seen)]
            seen.append("planner")
            if cut == "planner_pending":
                await halt()
            reply = {"tool_calls": [proposal]}
        else:
            seen.append("analysis")
            topic = dict(title="字幕", observation="字号小", recommendation="放大", members=["C:1"])
            reply = {"content": json.dumps({"topics": [topic]})}
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", **reply}}], "usage": {"total_tokens": 35}},
        )

    async with client(config, provider) as (_, svc):
        p = await svc.bridge.principal("demo")
        with monkeypatch.context() as inject:
            if cut == "before_operation":

                async def before_operation(*args):
                    await halt()

                inject.setattr(native_feedback, "execute", before_operation)
            if cut == "planner_paid":
                original = native_feedback.FeedbackRun.plan

                async def paid(*args):
                    await original(*args)
                    await halt()

                inject.setattr(native_feedback.FeedbackRun, "plan", paid)
            if cut in {"analysis_paid", "job_changed"}:
                original = workflow._process

                async def paid(*args, **kwargs):
                    await original(*args, **kwargs)
                    await halt()

                inject.setattr(workflow, "_process", paid)
            snap = await svc.create(p, {"message": "视频1001观众反馈报告"}, None)
            rid = snap["runId"]
            worker = svc.inflight[rid]
            await asyncio.wait_for(stopped.wait(), timeout=5)
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker
        job = await svc.store.get(p.owner, JOBS, rid)
        assert "never-store-this-key" not in json.dumps(job) and "messages" not in job
        assert job["planning_usage"] == (
            [0, 0] if cut == "planner_pending" else [seen.count("planner"), 35 * seen.count("planner")]
        )
        if cut == "job_changed":
            job["steps"].clear()
            await svc.store.put(p.owner, JOBS, rid, job)
    async with client(config, provider) as (_, svc):
        if task := svc.inflight.get(rid):
            await task
        row = await svc.record(p, rid)
        snap = row["snapshot"]
        if cut == "planner_pending":
            assert snap["errorCode"] == "OPERATION_RESULT_UNKNOWN" and seen == ["planner"]
            assert snap["totalModelCalls"] == 1 and row["observations"][0]["state"] == "UNKNOWN"
        elif cut == "job_changed":
            assert snap["errorCode"] == "INVALID_OPERATION_STATE"
            assert seen == ["planner", "planner", "analysis"]
        else:
            assert snap["status"] == "SUCCEEDED", snap["errorCode"]
            planning = {"before_operation": 0, "planner_paid": 1, "analysis_paid": 2}
            assert seen == ["planner"] * planning[cut] + ["analysis"]
            assert snap["totalModelCalls"] == len(seen) == len(row["observations"])
            assert row["usage"] == 35 * len(seen)
        assert len([event for event in row["events"] if event["type"] == "DONE"]) == 1
        assert "feedbackHash" not in row


async def test_expired_auth_at_delivery_can_pause_again_without_rebilling(monkeypatch):
    bridge = Bridge()
    async with client(LIVE, bridge) as (http, svc):
        check = svc.check_meta
        fail = True

        async def late_expiry(p, meta):
            if fail and meta.get("feedbackRunId"):
                raise AgentError("UNAUTHORIZED", 401)
            await check(p, meta)

        monkeypatch.setattr(svc, "check_meta", late_expiry)
        snap = await run(http, svc)
        rid = snap["runId"]
        p = await svc.bridge.principal("demo")
        url = "/api/agent/runs/" + rid
        for index in range(2):
            assert (await http.get(url + "/analysis")).json()["phase"] == "WAITING_AUTH"
            assert (await http.get(url + "/artifacts")).json() == []
            assert (await svc.store.get(p.owner, "pending_delivery", rid))["tokens"] == 45
            fail = index == 0
            assert (await http.post(url + "/analysis/resume")).status_code == 200
            if task := svc.inflight.get(rid):
                await task
        row = await svc.record(p, rid)
        assert row["snapshot"]["status"] == "SUCCEEDED"
        assert not await svc.store.get(p.owner, "pending_delivery", rid)
        assert len(row["observations"]) == bridge.calls == bridge.exports == 1
        assert row["usage"] == 45
        assert sum(e["type"] == "ARTIFACT_READY" for e in row["events"]) == 1


async def test_clarification_handoff_recovers_same_consent_after_restart(tmp_path, monkeypatch):
    cfg = replace(LIVE, database=database(tmp_path), feedback_require_visual=True)
    bridge = Bridge()
    async with client(cfg, bridge) as (http, svc):

        async def lost(*args):
            return None

        monkeypatch.setattr(svc.ledger, "deliver", lost)
        snap = await run(http, svc)
        rid = snap["runId"]
        url = "/api/agent/runs/" + rid
        p = await svc.bridge.principal("demo")
        pending = await svc.store.get(p.owner, "pending_delivery", rid)
        assert pending["outcome"]["meta"]["feedbackConsent"]["id"] == rid
    async with client(cfg, bridge) as (http, svc):
        assert (await http.post(url + "/analysis/resume")).status_code == 200
        if task := svc.inflight.get(rid):
            await task
        row = await svc.record(p, rid)
        assert row["snapshot"]["status"] == "NEEDS_INPUT"
        assert row["snapshot"]["clarification"] == pending["outcome"]["clarification"]
        assert row["meta"]["feedbackConsent"] == pending["outcome"]["meta"]["feedbackConsent"]
        assert (await svc.store.get(p.owner, JOBS, rid))["phase"] == "NEEDS_INPUT"
        assert not await svc.store.get(p.owner, "pending_delivery", rid)
        assert bridge.calls == 0 and bridge.exports == 1


@pytest.mark.parametrize("cut", ["older_checkpoint", "cancelled", "expired", "wrong_operation"])
async def test_stale_writer_cannot_replace_job(tmp_path, cut):
    cfg = Settings(database=database(tmp_path))
    async with client(cfg) as (_, svc):
        p = await svc.bridge.principal("demo")
        row, _ = await svc.ledger.admit(p, {"message": "视频1001观众反馈报告"}, None)
        rid = row["snapshot"]["runId"]
        task = await svc.prepare(p, row)
        await svc.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
        await svc.ledger.transition(p.owner, rid, "RUNNING", "WAITING_OPERATION")
        job = workflow.new_job(svc, task, workflow._range(task, task.message, "1001"))
        job["workflow"] = "feedback-v2"
        await persist(svc.store, p.owner, job)
        stale = deepcopy(job)
        if cut == "older_checkpoint":
            job["pending_call"] = "proposal"
            await persist(svc.store, p.owner, job)
        elif cut == "cancelled":
            await svc.ledger.stop(p.owner, rid, cancel=True)
        else:
            row = await svc.record(p, rid)
            if cut == "expired":
                row["deadline"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
            else:
                row["snapshot"]["operation"]["kind"] = "other"
            await svc.store.put(p.owner, "runs", rid, row)
        stale["phase"] = "WAITING_AUTH"
        with pytest.raises(
            AgentError, match="DEADLINE_EXCEEDED" if cut == "expired" else "INVALID_OPERATION_STATE"
        ):
            await persist(svc.store, p.owner, stale)
        assert await svc.store.get(p.owner, JOBS, rid) == job
    async with client(cfg) as (_, svc):
        assert rid not in svc.inflight
        snap = await svc.owned(p, rid)
        if cut == "cancelled":
            assert snap["status"] == "CANCELLED"
        else:
            assert (
                snap["errorCode"]
                == {
                    "expired": "DEADLINE_EXCEEDED",
                    "wrong_operation": "INVALID_OPERATION_STATE",
                    "older_checkpoint": "OPERATION_RESULT_UNKNOWN",
                }[cut]
            )


async def test_review_meter_archives_only_new_spans_at_each_renewal(tmp_path, monkeypatch):
    from test_feedback_v2_stages import Reviewer

    monkeypatch.setenv("ECHO_FEEDBACK_ANALYSIS", "review")
    cfg = replace(LIVE, database=database(tmp_path))
    bridge = Reviewer()
    granted = 0

    def provider(request):
        if request.url.path.endswith("/authorize") and bridge.calls > granted:
            return httpx.Response(401)
        return bridge(request)

    async with client(cfg, provider) as (http, svc):
        rid = (await run(http, svc))["runId"]
        p = await svc.bridge.principal("demo")
        url = f"/api/agent/runs/{rid}/analysis/resume"

    for granted in (1, 2):
        async with client(cfg, provider) as (http, svc):
            previous = await svc.record(p, rid)
            assert previous["phase"] == "waiting_auth"
            assert len(previous["observations"]) == granted
            assert previous["usage"] == granted * 100
            assert (await http.post(url)).status_code == 200
            if task := svc.inflight.get(rid):
                await task
            row = await svc.record(p, rid)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert bridge.exports == 1 and bridge.actions == ["confirm", "write"]
    assert len(row["observations"]) == len({span["start"] for span in row["observations"]}) == 2
    assert row["snapshot"]["totalModelCalls"] == 2 and row["usage"] == 200
