"""Exercise the final commit with mismatched domain receipts, including restored outcomes."""

import pytest
from test_guard_planning_v7 import demo as demo
from test_native_tools import call, facts, skill
from test_native_tools import env as env

from echoagent import delivery
from echoagent.contracts import AgentError, Outcome
from echoagent.feedback import workflow
from echoagent.video.bridge import video


async def assert_rejected(demo, monkeypatch, message, mutate, error="INVALID_EVIDENCE", **opts):
    run, svc, p = demo
    commit = svc.ledger.deliver
    injected = False

    async def fault(p, rid, out, *args, **kwargs):
        nonlocal injected
        mutate(out)
        injected = True
        return await commit(p, rid, out, *args, **kwargs)

    monkeypatch.setattr(svc.ledger, "deliver", fault)
    row = await run(message, **opts)
    snap = row["snapshot"]
    assert injected and snap["status"] == "FAILED" and snap["errorCode"] == error
    assert not snap["answer"] and not row["evidence"]
    assert not await svc.store.get(p.owner, "artifacts", snap["runId"])
    events = [e["type"] for e in row["events"]]
    assert events.count("DONE") == 1 and "ARTIFACT_READY" not in events


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda out: out.evidence[0]["data"].update(videoId=1002), id="wrong-target"),
        pytest.param(lambda out: out.evidence[0]["data"].update(date="2001-01-01"), id="wrong-day"),
        pytest.param(lambda out: out.meta.update(metricOwner="another-creator"), id="wrong-owner"),
        pytest.param(lambda out: out.evidence[0].update(runId="another-run"), id="borrowed-receipt"),
    ],
)
async def test_mismatched_receipt_cannot_be_committed(demo, monkeypatch, mutate):
    await assert_rejected(demo, monkeypatch, "查询视频1001昨天的弹幕数", mutate)


@pytest.mark.parametrize(
    ("message", "mutate", "error"),
    [
        (
            "视频1001的弹幕概览",
            lambda o: o.evidence[0]["analysis"]["query"].update(end="2000-01-01T00:00:00"),
            "INVALID_EVIDENCE",
        ),
        (
            "分析视频1001的弹幕",
            lambda o: o.evidence[0]["feedback"]["scope"].update(sources=["COMMENT"]),
            "INVALID_EVIDENCE",
        ),
        (
            "概括视频1001的主要内容。",
            lambda o: o.evidence[0]["videoContent"].update(sourceVersion="unknown"),
            "INVALID_EVIDENCE",
        ),
        (
            "给视频1001生成第2秒到第6秒的视频内容报告",
            lambda o: o.artifacts[0].update(evidenceId="borrowed"),
            "INVALID_ARTIFACT",
        ),
        (
            "给视频1001生成昨天的评论反馈报告",
            lambda o: o.evidence[0]["feedback"].update(artifactId="rp_other"),
            "INVALID_EVIDENCE",  # Committed feedback first checks the acknowledged result.
        ),
        (
            "给视频1001生成评论草稿",
            lambda o: o.evidence[0].update(id="unlinked"),
            "INVALID_DRAFT",
        ),
    ],
)
async def test_receipts_and_deliverables_are_atomic(demo, monkeypatch, message, mutate, error):
    await assert_rejected(demo, monkeypatch, message, mutate, error)


async def test_historical_video_report_needs_a_source_evidence_id(demo, monkeypatch):
    run, _, _ = demo
    source = await run("给视频1001生成第2秒到第6秒的视频内容报告")
    assert source["snapshot"]["status"] == "SUCCEEDED"
    await assert_rejected(
        demo,
        monkeypatch,
        "查看上次视频内容报告",
        lambda out: out.evidence[0]["lookup"]["data"].pop("source_evidence_id"),
        sessionId=source["snapshot"]["sessionId"],
    )


async def test_transcript_cannot_change_the_authorized_tenant(demo, monkeypatch):
    run, svc, p = demo
    identity = await video(svc).identity(p, "1001")
    ctx = {"videoId": "1001", "playbackMs": 70000, "sourceVersion": identity["asset"]["sourceVersion"]}
    message = "读取刚才的转写"
    original = await run(message, context=ctx)
    assert original["snapshot"]["status"] == "SUCCEEDED"
    await assert_rejected(
        demo,
        monkeypatch,
        message,
        lambda out: out.evidence[0]["transcript"]["context"].update(tenantId="other"),
        context=ctx,
    )


async def test_feedback_report_requires_reciprocal_references_before_staging(demo):
    run, svc, p = demo
    row = await run("给视频1001生成昨天的评论反馈报告")
    snap = row["snapshot"]
    items = (await svc.store.get(p.owner, "artifacts", snap["runId"]))["items"]
    fact = {k: v for k, v in row["evidence"][0].items() if k not in {"runId", "owner"}}
    out = Outcome(
        snap["answer"]["text"], meta=row["meta"], evidence=[fact], artifacts=items, tools=row["tools"]
    )
    delivery.validate(out)
    fact["feedback"]["artifactId"] = "rp_other"
    with pytest.raises(AgentError, match="INVALID_ARTIFACT"):
        delivery.validate(out)


async def test_report_tool_with_no_eligible_feedback_does_not_claim_an_artifact(env, monkeypatch):
    run, _, _, _ = env
    export = workflow.export

    async def low_information(*args):
        rows, receipt = await export(*args)
        return [r.model_copy(update={"text": "哈哈哈"}) for r in rows], receipt

    monkeypatch.setattr(workflow, "export", low_information)
    row = await run(
        "给视频1001生成观众反馈报告",
        skill("audience-report"),
        call("prepare_feedback_materials"),
        lambda body: call("generate_feedback_report", {"materials_id": facts(body)["materials_id"]}),
    )
    assert row["snapshot"]["status"] == "SUCCEEDED", row["snapshot"]["errorCode"]
    assert row["evidence"][0]["feedback"]["status"] == "NO_FEEDBACK"
    assert all(e["type"] != "ARTIFACT_READY" for e in row["events"])
