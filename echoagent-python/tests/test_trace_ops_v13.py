"""Call-safe byte attribution and authenticated, owner-local Trace maintenance."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from test_chat_digest_v7 import chat, story
from test_feedback_v2_stages import Reviewer
from test_feedback_workflow import LIVE, client, run
from test_storage_pooled_v9 import private_database as private_database
from test_trace_hardening_v6 import SECRET, create, due, opened

from echoagent import telemetry, trace_metrics
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.model import Model, Usage, usage
from echoagent.trace_ops import TraceOps, main


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


async def test_bytes_are_measured_on_sent_input_not_characters_or_token_estimates(tmp_path):
    requests = []

    def provider(req):
        requests.append(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": SECRET}}]})

    messages = [
        {"role": "system", "content": "系统🚁"},
        {"role": "user", "content": "摘要旧话"},
        {"role": "user", "content": "偏好"},
        {"role": "user", "content": SECRET + "\n问题"},
        {"role": "assistant", "content": None, "tool_calls": [dict(id=SECRET)]},
        {"role": "tool", "content": "已校验证据", "tool_call_id": SECRET},
    ]
    tools = [{"name": "查询", "description": SECRET}]
    meter = Usage()
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        model = Model(
            http, Settings(model_name="adapter", model_url="https://local.invalid", model_token=SECRET)
        )
        token = usage.set(meter)
        try:
            with trace_metrics.observed(
                chatMode="DIGEST", chatPairs=1, chatSummaryPairs=2, memory_index=2, digest_bytes=6
            ):
                await model.invoke(messages, tools)
            await model.invoke([messages[3]])
        finally:
            usage.reset(token)
    first, second = meter.observations
    expected = {
        "system": 10,
        "history": 6 + len(compact(messages[4]["tool_calls"])),
        "digest": 6,
        "memory": 6,
        "user": len(messages[3]["content"].encode()),
        "tools": len(compact(tools)),
        "evidence": 15,
    }
    assert SECRET not in str(meter.observations)
    assert first["context"]["sizes"] == expected
    assert first["context"]["request"] == len(requests[0])
    assert second["context"]["sizes"]["memory"] == 0
    assert second["context"]["mode"] == "NONE"
    fields, _ = trace_metrics.model_attributes(first)
    assert fields["context.input_bytes"] == sum(expected.values())
    assert sum(fields[f"context.{key}_share"] for key in expected) == pytest.approx(1)
    assert fields["context.slot_bytes"] == [
        f"{slot}:{expected[k]}" for k, slot in trace_metrics.SLOTS.items()
    ]

    async with opened(lambda _: httpx.Response(204), trace_dir=str(tmp_path)) as (svc, p):
        rid = (await create(svc, p))["runId"]
        row = await svc.record(p, rid)
        row["observations"] = [first]
        spans, body = telemetry.render(row)
        attrs = spans[1]["attributes"]
        assert attrs["context.present_slots"] == list(trace_metrics.SLOTS.values())
        assert attrs["detail.output_kind"] == "METADATA_ONLY"
        await telemetry.export(svc, row)
        sent = telemetry.otlp(spans)
        archived = next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8")
        assert SECRET not in str((sent, body, archived, telemetry.record(spans[1])))
        assert "偏好" not in archived and "已校验证据" not in archived
        exported = sent["resourceSpans"][0]["scopeSpans"][0]["spans"][1]["attributes"]
        assert any(a["key"] == "context.slot_bytes" and "arrayValue" in a["value"] for a in exported)
        if shutil.which("node"):
            script = """
            import assert from 'node:assert/strict'
            import { readFileSync } from 'node:fs'
            import { parseTraceFile } from './trace-data.mjs'
            import { contextDetails } from './trace-presentation.mjs'
            const [trace] = parseTraceFile(readFileSync(0,'utf8'))
            const model = trace.nodes.find(n => n.name === 'agent.model')
            const ctx = contextDetails(model)
            assert.ok(ctx.visible)
            assert.equal(ctx.slots.length,7)
            assert.equal(ctx.slots.find(x => x.name === 'memory_context').bytes,6)
            """
            subprocess.run(
                ["node", "--input-type=module", "-e", script],
                input=archived,
                text=True,
                encoding="utf-8",
                check=True,
                timeout=15,
                cwd=Path(__file__).resolve().parents[2] / "EchoVideo/front/src/trace",
            )


@pytest.mark.parametrize("bad", [None, SECRET, {}, {"mode": SECRET}, {"sizes": {"evidence": SECRET}}])
def test_legacy_or_damaged_observation_never_copies_arbitrary_metadata(bad):
    assert trace_metrics.context_attributes(bad) == {}
    span = {"attributes": {"run.id": "x"}}
    trace_metrics.feedback_dependencies(span, bad, {})
    assert span == {"attributes": {"run.id": "x"}}


@pytest.mark.parametrize(
    "key,value",
    [("mode", SECRET), ("pairs", True), ("summarized", -1), ("omitted", None), ("request", 2**60)],
)
def test_forbid_non_numeric_or_unbounded_measurements(key, value):
    receipt = trace_metrics.measure({"messages": []})
    receipt[key] = value
    assert trace_metrics.context_attributes(receipt) == {}


async def test_concurrent_metering_uses_host_provenance_not_user_controlled_prefixes():
    async def measure(overrides):
        with trace_metrics.observed(**overrides):
            await asyncio.sleep(0)
            return trace_metrics.measure({"messages": [dict(role="user", content="参考偏好数据：" + SECRET)]})

    user, feedback = await asyncio.gather(
        measure({}), measure(dict(evidence=4, parents=(), stage="proposal"))
    )
    assert not user["sizes"]["memory"] and not user["sizes"]["evidence"]
    assert feedback["sizes"]["evidence"] == 4 and feedback["sizes"]["user"] == user["sizes"]["user"] - 4
    assert "stage" not in user and feedback["stage"] == "proposal"
    assert trace_metrics.inputs.get() is None


async def test_compaction_records_only_the_projected_turns(monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "0")
    cfg = Settings(
        model_url="https://localhost.invalid", model_token=SECRET, model_name="test", chat_summaries=True
    )
    async with chat(cfg) as (_, _, send, calls):
        _, row = await story(send, 15)
        msg = calls[-1][1]["content"]
        digest = json.loads(msg[msg.index("[") :])[0]
        spans, _ = telemetry.render(row)
        attrs = spans[1]["attributes"]
        assert attrs["context.digest_bytes"] == len(compact(digest))
        assert attrs["context.history_bytes"] + attrs["context.digest_bytes"] == len(msg.encode())
        assert attrs["context.history_mode"] == row["meta"]["chatMode"]
        assert attrs["context.history_pairs"] == row["meta"]["chatPairs"]
        assert attrs["context.summary_pairs"] == row["meta"]["chatSummaryPairs"]
        assert attrs["context.omitted_turns"] == digest["omittedTurns"]
        assert "小柒" not in str(spans)


@pytest.mark.parametrize(("mode", "count", "final"), [("review", 1, "WRITING"), ("batch", 121, "MERGE")])
async def test_feedback_edges_are_real_span_ids(monkeypatch, mode, count, final):
    monkeypatch.setenv("ECHO_FEEDBACK_ANALYSIS", mode)
    bridge = Reviewer()
    bridge.rows = count
    async with client(LIVE, bridge) as (http, svc):
        snap = await run(http, svc)
        assert snap["status"] == "SUCCEEDED"
        spans = (await http.get("/api/agent/traces/" + snap["traceId"])).raise_for_status().json()
        stages = [s for s in spans if "analysis.phase" in s["attributes"]]
        assert len(stages) == len(bridge.actions)
        attrs = stages[-1]["attributes"]
        assert attrs["analysis.phase"] == final and attrs["analysis.job_id"] == snap["runId"]
        assert attrs["analysis.dependencies_complete"]
        assert attrs["analysis.predecessor_span_ids"] == [s["spanId"] for s in stages[:-1]]
        assert all(s["attributes"]["context.evidence_bytes"] > 0 for s in stages)
        assert "希望调大字幕" not in str(spans)


def test_no_fabricated_dependency_when_confirmation_was_a_cache_hit():
    span = {"attributes": {"run.id": "job"}, "status": "OK", "spanId": "new"}
    trace_metrics.feedback_dependencies(span, dict(stage="writing", parents=["confirmation"]), {})
    assert span["attributes"]["analysis.predecessor_span_ids"] == []
    assert not span["attributes"]["analysis.dependencies_complete"]


async def quarantine(svc, user, message="你能做什么"):
    snap = await create(svc, user, message)
    await due(svc, snap["runId"], attempts=4)
    await telemetry.flush(svc)
    assert await svc.store.get(*telemetry.DEAD, snap["runId"])
    return snap


@pytest.mark.parametrize("normalized", [False, True])
async def test_scoped_listing_keyset_pages_and_time_filter(normalized):
    async with opened(lambda _: httpx.Response(500, text=SECRET), storage_normalized=normalized) as (svc, p):
        other = await svc.bridge.principal("other")
        ops = TraceOps(svc, p)
        runs = [(await quarantine(svc, p))["runId"] for _ in range(4)]
        hidden = (await quarantine(svc, other))["runId"]
        first = await ops.list(limit=2, reason="HTTP_STATUS")
        assert first["nextCursor"]
        last = await ops.list(limit=2, cursor=first["nextCursor"])
        assert last["nextCursor"] is None
        items = first["items"] + last["items"]
        assert [i["runId"] for i in items] == runs
        assert all(i.keys() == {"runId", "attempts", "reason", "failedAt"} for i in items)
        assert SECRET not in str(items) and p.owner not in str(items)
        assert not (await ops.list(reason="TIMEOUT"))["items"]
        assert (await ops.list(since=items[1]["failedAt"], before=items[3]["failedAt"]))["items"] == items[
            1:3
        ]
        assert not (await ops.replay(run_id=hidden))["queued"]
        assert not (await TraceOps(svc, other).list(run_id=runs[0]))["items"]
        with pytest.raises(AgentError, match="FORBIDDEN"):
            await TraceOps(svc, replace(p, token=other.token)).list()


@pytest.mark.parametrize("normalized", [False, True])
async def test_atomic_replay_claims_once_under_concurrency_and_increments_audit(normalized):
    attempts = []

    def reject(req):
        attempts.append(req.content)
        return httpx.Response(503 if len(attempts) < 3 else 204)

    async with opened(reject, storage_normalized=normalized) as (svc, p):
        snap = await quarantine(svc, p)
        rid = snap["runId"]
        ops = TraceOps(svc, p)
        for count in (1, 2):
            results = await asyncio.gather(*(ops.replay(run_id=rid) for _ in range(4)))
            assert sum(r["queued"] for r in results) == 1
            audit = await svc.store.get(p.owner, telemetry.REPLAY, rid)
            assert audit["count"] == count and SECRET not in str(audit)
            pending = await svc.store.due(*telemetry.OUTBOX)
            assert list(pending) == [rid] and pending[rid]["attempts"] == 0
            assert not await svc.store.get(*telemetry.DEAD, rid)
            await due(svc, rid, attempts=4)
            await telemetry.flush(svc)
            assert not await svc.store.due(*telemetry.OUTBOX)
        assert len(attempts) == 3 and len(set(attempts)) == 1
        assert (await ops.replay(run_id=rid))["queued"] == 0
        await svc.ledger.delete_session(p.owner, snap["sessionId"])
        assert not await svc.store.get(p.owner, telemetry.REPLAY, rid)


@pytest.mark.parametrize("normalized", [False, True])
@pytest.mark.parametrize(
    "kind",
    [
        "session",
        "index",
        "deleted",
        "revoked",
        "modified",
        "during",
        "pending",
        "stale",
        "no_exporter",
        "actor",
        "audit",
        "epochs",
        "overview",
    ],
)
async def test_replay_revalidates_live_access_and_version(monkeypatch, normalized, kind):
    async with opened(lambda _: httpx.Response(503), storage_normalized=normalized) as (svc, p):
        snap = await quarantine(svc, p, "视频1001昨天有多少条弹幕")
        rid = snap["runId"]
        ops = TraceOps(svc, p)
        original = svc.record
        if kind == "session":
            if normalized:
                from echoagent.storage_relational import RelationalTx

                old = RelationalTx.get

                async def no_session(tx, o, ns, k):
                    return None if ns == "sessions" else await old(tx, o, ns, k)

                monkeypatch.setattr(RelationalTx, "get", no_session)
            else:
                await svc.store.delete(p.owner, "sessions", snap["sessionId"])
        elif kind == "index":
            await svc.store.delete(p.owner, "traces", snap["traceId"])
        elif kind == "deleted":

            async def remove(*args):
                before = await original(*args)
                await svc.ledger.delete_session(p.owner, snap["sessionId"])
                return before

            monkeypatch.setattr(svc, "record", remove)
        elif kind == "revoked":

            async def deny(*args, **kwargs):
                raise AgentError("FORBIDDEN", 403)

            monkeypatch.setattr(svc.bridge, "require", deny)
        elif kind in ("modified", "during", "stale"):

            async def mutate():
                row = await svc.store.get(p.owner, "runs", rid)
                row["snapshot"]["executionPolicy"]["contentHash"] = "f" * 64
                await svc.store.put(p.owner, "runs", rid, row)

            if kind == "during":

                async def raced(*args):
                    before = await original(*args)
                    await mutate()
                    return before

                monkeypatch.setattr(svc, "record", raced)
            else:
                if kind == "stale":
                    assert (await ops.replay(run_id=rid))["queued"] == 1
                await mutate()
                if kind == "stale":
                    await telemetry.flush(svc)
                    assert (await svc.store.get(*telemetry.DEAD, rid))["reason"] == "STALE_REPLAY"
        elif kind == "pending":
            await svc.store.put(*telemetry.OUTBOX, rid, {"owner": p.owner})
        elif kind == "actor":

            async def expire(*args):
                result = await original(*args)

                async def denied(*args):
                    raise AgentError("UNAUTHORIZED", 401)

                monkeypatch.setattr(svc.bridge, "principal", denied)
                return result

            monkeypatch.setattr(svc, "record", expire)
        elif kind == "audit":
            await svc.store.put(p.owner, telemetry.REPLAY, rid, [SECRET])
        elif kind in ("epochs", "overview"):
            # Legacy markers without a quarantine version still check live consent.
            await svc.store.delete(p.owner, telemetry.REPLAY, rid)
            row = await svc.store.get(p.owner, "runs", rid)
            if kind == "epochs":
                row["meta"]["historyAccess"] = [dict(chatDigest=dict(epochs=[99, 1]))]
            else:
                row["meta"]["memoryOverview"] = [99, 1, 1]
            await svc.store.put(p.owner, "runs", rid, row)
        elif kind == "no_exporter":
            svc.settings = replace(svc.settings, otlp_url=None)
        with pytest.raises(AgentError):
            await ops.replay(run_id=rid)
        if kind != "pending":
            assert not await svc.store.get(*telemetry.OUTBOX, rid)
        assert bool(await svc.store.get(*telemetry.DEAD, rid)) == (kind != "deleted")


@pytest.mark.parametrize("normalized", [False, True])
async def test_prune_only_expired_and_bounded_batch_replay(normalized):
    async with opened(lambda _: httpx.Response(503), storage_normalized=normalized) as (svc, p):
        other = await svc.bridge.principal("other")
        ops = TraceOps(svc, p)
        a, b, c = [(await quarantine(svc, p))["runId"] for _ in range(3)]
        hidden = (await quarantine(svc, other))["runId"]
        for rid in (a, hidden):
            old = await svc.store.get(*telemetry.DEAD, rid)
            old["failedAt"] = (datetime.now(UTC) - timedelta(days=40)).isoformat()
            await svc.store.put(*telemetry.DEAD, rid, old)
        assert (await ops.prune(older_than_days=30))["removed"] == 1
        assert await svc.store.get(*telemetry.DEAD, hidden)
        assert await svc.store.get(p.owner, "runs", a)
        first = await ops.replay(batch_size=1)
        assert first["queued"] == 1 and first["nextCursor"]
        assert (await ops.replay(batch_size=1, cursor=first["nextCursor"]))["queued"] == 1
        assert set(await svc.store.due(*telemetry.OUTBOX)) == {b, c}


@pytest.mark.parametrize(
    ("name", "kwargs"),
    [
        ("list", dict(limit=0)),
        ("list", dict(limit=101)),
        ("list", dict(limit=True)),
        ("list", dict(reason=SECRET)),
        ("list", dict(cursor=SECRET)),
        ("list", dict(since="2025-01-01")),
        ("list", dict(before=SECRET)),
        ("replay", {}),
        ("replay", dict(run_id=SECRET)),
        ("replay", dict(batch_size=0)),
        ("replay", dict(run_id="invalid", batch_size=1)),
        ("prune", dict(older_than_days=0)),
        ("prune", dict(older_than_days=True)),
        ("prune", dict(older_than_days=36501)),
    ],
)
async def test_invalid_controls(name, kwargs):
    async with opened(lambda _: pytest.fail()) as (svc, p):
        with pytest.raises(AgentError, match="INVALID_REQUEST"):
            await getattr(TraceOps(svc, p), name)(**kwargs)


@pytest.mark.parametrize("field", ["payload", "failedAt", "reason", "attempts"])
async def test_invalid_legacy_marker_never_becomes_content(field):
    async with opened(lambda _: httpx.Response(500)) as (svc, p):
        rid = (await quarantine(svc, p))["runId"]
        marker = await svc.store.get(*telemetry.DEAD, rid)
        await svc.store.put(*telemetry.DEAD, rid, {**marker, field: SECRET})
        with pytest.raises(AgentError, match="STORAGE_CORRUPT") as error:
            await TraceOps(svc, p).list()
        assert SECRET not in str(error.value)


@pytest.mark.parametrize("normalized", [False, True])
async def test_cli_uses_existing_database_without_dispatch(tmp_path, normalized, monkeypatch, capsys):
    database = "sqlite+aiosqlite:///" + (tmp_path / "agent.db").as_posix()
    async with opened(lambda _: httpx.Response(503), database=database, storage_normalized=normalized) as (
        svc,
        p,
    ):
        rid = (await quarantine(svc, p))["runId"]
    root = tmp_path / "traces"
    for key in list(os.environ):
        if key.startswith("ECHO_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("ECHO_DATABASE", database)
    monkeypatch.setenv("ECHO_STORAGE_NORMALIZED", str(int(normalized)))
    monkeypatch.setenv("ECHO_TRACE_DIR", str(root))
    monkeypatch.setenv("ECHO_TRACE_OPS_TOKEN", "demo")

    async def execute(*args, valid=True):
        monkeypatch.setattr(sys, "argv", ["echoagent.trace_ops", *args])
        capsys.readouterr()
        if valid:
            await asyncio.to_thread(main)
        else:
            with pytest.raises(SystemExit):
                await asyncio.to_thread(main)
        out, err = capsys.readouterr()
        assert SECRET not in out + err and "Traceback" not in err
        return json.loads(out if valid else err)

    assert (await execute("list", "--owner", p.owner))["items"][0]["runId"] == rid
    assert (await execute("list", "--owner", "other", valid=False))["code"] == "FORBIDDEN"
    assert (await execute("prune", "--older-than-days", "1"))["removed"] == 0
    assert (await execute("replay", "--run-id", rid))["queued"] == 1
    assert not root.exists()
    assert (await execute("replay", "--batch-size", "2"))["queued"] == 0
    monkeypatch.setenv("ECHO_TRACE_OPS_TOKEN", SECRET)
    assert (await execute("list", valid=False))["code"] == "UNAUTHORIZED"
    assert (await execute("list", "--bogus", SECRET, valid=False))["code"] == "INVALID_REQUEST"
    async with opened(lambda _: httpx.Response(204), database=database, storage_normalized=normalized) as (
        svc,
        _,
    ):
        assert await svc.store.get(*telemetry.OUTBOX, rid)
        await telemetry.flush(svc)
        assert not await svc.store.get(*telemetry.OUTBOX, rid)


async def test_pooled_owner_guard_and_normalized_due_index(private_database):
    pooled = private_database != Settings.database
    async with opened(
        lambda _: httpx.Response(502),
        database=private_database,
        storage_normalized=True,
        storage_pooled=pooled,
    ) as (svc, p):
        rid = (await quarantine(svc, p))["runId"]
        ops = TraceOps(svc, p)
        assert (await ops.list(reason="HTTP_STATUS"))["items"][0]["runId"] == rid
        assert (await ops.replay(run_id=rid))["queued"] == 1
        assert list(await svc.store.due(*telemetry.OUTBOX)) == [rid]
        await due(svc, rid, attempts=4)
        await telemetry.flush(svc)
        assert (await svc.store.get(p.owner, telemetry.REPLAY, rid))["count"] == 1
        assert (await ops.replay(run_id=rid))["queued"] == 1
