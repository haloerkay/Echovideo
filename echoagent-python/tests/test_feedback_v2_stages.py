import asyncio
import json

import httpx
import pytest
from test_feedback_workflow import LIVE, Bridge, client, run

from echoagent.contracts import AgentError
from echoagent.feedback import recoverable
from echoagent.feedback.snapshot import compact
from echoagent.feedback.stages import assignments, confirm, write

TOPIC = {"members": ["C:7"], "representativeIds": ["C:7"], "title": "字幕问题", "frameMs": [999]}
DRAFT = {
    "id": "T1",
    "observation": "反馈提及字幕",
    "recommendation": "核对字号",
    "tone": "建议",
    "replyDraft": "谢谢建议",
    "replyDraftEvidence": "希望调大字幕",
}


def output(*topics):
    return compact({"topics": topics}).decode()


class Reviewer(Bridge):
    def __init__(self):
        super().__init__("希望调大字幕并加粗")
        self.actions = []
        self.reject = 0
        self.rows = 1

    def __call__(self, req):
        if req.url.path.endswith("/feedback-snapshot") and self.rows > 1:
            source = super().__call__(req)
            unit, receipt = map(json.loads, source.content.splitlines())
            receipt["receipt"]["counts"]["comments"] = self.rows
            rows = [
                {"unit": {**unit["unit"], "id": f"C:{n}", "originalId": str(n), "text": self.text + str(n)}}
                for n in range(1, self.rows + 1)
            ]
            return httpx.Response(
                200, headers=source.headers, content=b"\n".join(map(compact, [*rows, receipt]))
            )
        if not req.url.path.endswith("/chat/completions"):
            return super().__call__(req)
        self.calls += 1
        data = json.loads(json.loads(req.content)["messages"][1]["content"])
        if isinstance(data, list):
            ids = [row["id"] for row in data]
            self.actions.append("merge" if ids[0].startswith("G") else "classify")
            result = output(
                {"title": "合并", "observation": "涉及字幕", "recommendation": "检查", "members": ids}
            )
        elif "maxTopics" in data:
            self.actions.append("confirm")
            assert data["maxTopics"] == 2 and data["direct"]
            result = output({**TOPIC, "members": ["C:999"]}) if self.reject else output(TOPIC)
            self.reject = max(0, self.reject - 1)
        else:
            self.actions.append("write")
            assert data["topics"][0]["frameMs"] == []
            result = output(DRAFT)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": result}}],
                "usage": {"total_tokens": 100},
            },
        )


async def facts(http, snap):
    assert snap["status"] == "SUCCEEDED", snap.get("errorCode")
    response = await http.get(f"/api/agent/runs/{snap['runId']}/evidence/{snap['answer']['evidenceIds'][0]}")
    return response.json()["feedback"]


async def test_review_repair_cache_and_explicit_bypass(monkeypatch):
    monkeypatch.setenv("ECHO_FEEDBACK_ANALYSIS", "review")
    monkeypatch.setenv("ECHO_FEEDBACK_REUSE", "1")
    bridge = Reviewer()
    bridge.reject = 1
    async with client(LIVE, bridge) as (http, svc):
        first = await facts(http, await run(http, svc))
        assert first["method"]["corrections"] == 1
        assert first["topics"][0]["replyDraft"] == DRAFT["replyDraft"]
        assert first["topics"][0]["selectedFrameMs"] == []
        assert bridge.actions == ["confirm", "confirm", "write"]
        await run(http, svc)
        count = bridge.calls
        reused = await facts(http, await run(http, svc))
        assert reused["method"]["reused_steps"] == 2 and bridge.calls == count
        await run(http, svc, "重新生成反馈报告")
        assert bridge.calls == count + 2


async def test_review_resume_between_paid_calls(monkeypatch):
    monkeypatch.setenv("ECHO_FEEDBACK_ANALYSIS", "review")
    bridge = Reviewer()
    bridge.expire = True
    async with client(LIVE, bridge) as (http, svc):
        pending = await run(http, svc)
        assert pending["status"] == "WAITING_OPERATION"
        rid = pending["runId"]
        url = f"/api/agent/runs/{rid}"
        bridge.expire = False
        assert (await http.get(url + "/analysis")).json()["charged_tokens"] == 100
        assert (await http.post(url + "/analysis/resume")).status_code == 200
        if worker := svc.inflight.get(rid):
            await worker
        snap = (await http.get(url)).json()
        assert snap["status"] == "SUCCEEDED" and snap["modelCalls"] == 2
        assert (await http.get(url + "/analysis")).json()["charged_tokens"] == 200
        assert bridge.actions == ["confirm", "write"] and bridge.exports == 1


async def test_cancellation_fences_next_stage(monkeypatch):
    monkeypatch.setenv("ECHO_FEEDBACK_ANALYSIS", "review")
    bridge = Reviewer()
    started, release = asyncio.Event(), asyncio.Event()

    async def respond(req):
        result = bridge(req)
        if req.url.path.endswith("/chat/completions"):
            started.set()
            await release.wait()
        return result

    async with client(LIVE, respond) as (http, svc):
        r = await http.post(
            "/api/agent/runs", json={"message": "生成反馈报告", "context": {"videoId": "1001"}}
        )
        rid = r.json()["runId"]
        async with asyncio.timeout(5):
            await started.wait()
            await http.post(f"/api/agent/runs/{rid}/cancel")
            release.set()
            if w := svc.inflight.get(rid):
                await asyncio.gather(w, return_exceptions=True)
        assert (await http.get(f"/api/agent/runs/{rid}")).json()["status"] == "CANCELLED"
        assert bridge.actions == ["confirm"]


async def test_batch_maps_and_reduces_sealed_children(monkeypatch):
    monkeypatch.setenv("ECHO_FEEDBACK_ANALYSIS", "batch")
    bridge = Reviewer()
    bridge.rows = 321
    async with client(LIVE, bridge) as (http, svc):
        report = await facts(http, await run(http, svc))
        assert report["method"]["confirmed_records"] == 321
        assert report["method"]["selection"]["merge_depth"] == 2
        assert bridge.actions == ["classify"] * 5 + ["merge"] * 2
        quick = await facts(http, await run(http, svc, "分析观众反馈"))
        assert quick["method"]["confirmed_records"] == 320 and quick["method"]["unclassified"] == 1


def test_review_overlap_counts_representatives_quotes_noise_and_sampled_moments():
    evidence = {"C:7": {"text": "希望调整字号"}, "C:8": {"text": "字号小"}, "D:1": {"text": "抽奖中奖"}}
    payload = {
        "maxTopics": 2,
        "direct": False,
        "evidence": [{"id": k} for k in evidence],
        "sampledEvents": [999],
        "independent": ["D:1"],
    }
    with pytest.raises(AgentError, match="INVALID_ANALYSIS"):
        confirm(output(TOPIC), payload)
    first = {**TOPIC, "members": ["C:7", "C:8"]}
    second = {
        **TOPIC,
        "title": "互动",
        "members": ["D:1"],
        "representativeIds": ["D:1"],
        "kind": "INTERACTION_NOISE",
    }
    confirmed = confirm(output(first, second), payload)
    assert confirmed["T1"].frameMs == [999] and confirmed["T2"].frameMs == []
    proposals, details = write(output(DRAFT, {**DRAFT, "id": "T2"}), confirmed, evidence)
    assert not proposals[1].recommendation and not details["T1"]["replyDraft"]
    for invalid in (
        output(DRAFT, DRAFT),
        output(DRAFT),
        output({**DRAFT, "observation": "「捏造」"}, {"id": "T2", "observation": "赞", "recommendation": ""}),
    ):
        with pytest.raises(AgentError, match="INVALID_ANALYSIS"):
            write(invalid, confirmed, evidence)


@pytest.mark.parametrize("ids", [["A"], ["A", "A"], ["A", "X"]])
def test_assignment_coverage_and_recovery_flags(ids):
    with pytest.raises(AgentError, match="INVALID_ANALYSIS"):
        assignments(
            output({"title": "主题", "members": ids, "observation": "观察", "recommendation": ""}), ["A", "B"]
        )
    job = {"workflow": "feedback-v2", "request": {"videoId": 1001}, "phase": "ANALYZING"}
    assert recoverable(job)
    for uncertain in ("pending_call", "video_reserved", "vector_reserved"):
        assert not recoverable({**job, uncertain: True})


async def test_interleaved_source_snapshot_reloads_same_order():
    from echoagent.feedback.stores import load_chunks

    async with client() as (http, svc):
        snap = await run(http, svc)
        p = await svc.bridge.principal("demo")
        job = await svc.store.get(p.owner, "feedback_jobs", snap["runId"])
        rows, _ = await load_chunks(svc.store, p.owner, job)
        by_id = {row.id: i for i, row in enumerate(rows)}
        both = next(t for t in job["report"]["topics"] if t["commentCount"] and t["danmakuCount"])
        assert both["members"] == sorted(both["members"], key=by_id.get)
