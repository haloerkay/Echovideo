"""TraceEnvelope 1.1 and analysis record 1.0. Attribution only, no body capture."""

import asyncio
import hashlib
import json
import logging
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import NAMESPACE_URL, uuid5

import httpx

from .catalog import SKILLS, TOOLS
from .contracts import AgentError
from .ledger import ACTIVE, fingerprint
from .structured import decode_object
from .task_view import JOINT_VERSION
from .trace_metrics import feedback_dependencies, model_attributes, usage_summary

MAX_SPANS = 2000
MAX_ATTEMPTS = 5
EXPORT_TIMEOUT = 5
EXPORT_CONCURRENCY = 4
BATCH_LIMIT = 128
MAX_ACK_BYTES = 65536
OUTBOX = ("_", "trace_outbox")
DEAD = ("_", "trace_dead_letter")
REPLAY = "trace_replay"
log = logging.getLogger(__name__)


def ns(iso):
    dt = datetime.fromisoformat(iso)
    return int(dt.timestamp()) * 10**9 + dt.microsecond * 1000


def _encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def _envelope(value):
    return _encode(
        {
            "schemaVersion": "1.0",
            "kind": "METADATA_ONLY",
            "state": "COMPLETE",
            "requiresSourceGuard": False,
            "redacted": False,
            "originalBytes": len(_encode(value)),
            "value": value,
        }
    )


def _metadata(span):
    """Expose a bounded execution receipt. Never serialize a request, message, tool payload or exception."""
    attrs = span["attributes"]
    result = {"capture": "METADATA_ONLY", "status": attrs["node.status"]}
    for key in (
        "model.name",
        "model.usage_state",
        "model.input_tokens",
        "model.output_tokens",
        "model.total_tokens",
        "model.response_ms",
        "model.first_token_ms",
        "model.decision",
        "tool.name",
        "tool.success",
        "skill.name",
        "timing.kind",
        "faq.id",
    ):
        if attrs.get(key) is not None:
            result[key] = attrs[key]
    return _envelope(result)


def _link(span, body):
    digest = hashlib.sha256(body).hexdigest()
    span["payload"] = dict(direction="output", bytes=len(body), sha=digest)
    span["attributes"].update(
        {
            "detail.output_ref": f"{span['spanId']}/output/{len(body)}/{digest}",
            "detail.output_state": "COMPLETE",
            "detail.output_kind": "METADATA_ONLY",
        }
    )


def detail(row, span_id, direction, size, digest):
    spans, root_body = render(row)
    for span in spans:
        if span["spanId"] == span_id and span.get("payload") == dict(
            direction=direction, bytes=size, sha=digest
        ):
            return root_body if span is spans[0] else _metadata(span)
    # The v4 root receipt used the same public metadata without an envelope.
    if span_id == spans[0]["spanId"] and direction == "output":
        legacy = _encode(json.loads(root_body)["value"])
        if size == len(legacy) and digest == hashlib.sha256(legacy).hexdigest():
            return legacy
    raise AgentError("TRACE_NOT_FOUND", 404)


def render(row):
    s = row["snapshot"]
    rid, tid = s["runId"], s["traceId"]
    root = tid[:16]

    def span(name, index, start, end, attrs, status):
        sid = root if not index else hashlib.sha256(f"{tid}/{index}".encode()).hexdigest()[:16]
        base = {
            "run.id": rid,
            "run.turn_seq": s["turnSeq"],
            "run.status": s["status"],
            "task.id": rid,
            "task.scope": "REQUEST",
            "turn.id": rid,
        }
        return dict(
            schemaVersion="1.1",
            eventId=str(uuid5(NAMESPACE_URL, tid + sid)),
            serviceName="echoagent-python",
            serviceVersion="0.9.0",
            traceId=tid,
            spanId=sid,
            parentSpanId=root if index else "0" * 16,
            name=name,
            kind="INTERNAL" if not index else "CLIENT",
            startTimeUnixNano=start,
            endTimeUnixNano=max(end, start),
            durationNanos=max(0, end - start),
            status=status,
            attributes={**base, **attrs},
        )

    live = row.get("liveMeter") or {}
    calls = max(s["totalModelCalls"], live.get("calls", 0))
    captured = row.get("observations", [])
    pending = live.get("observations", [])
    tools = row.get("toolSpans", [])
    if 1 + len(captured) + len(pending) + len(tools) > MAX_SPANS:
        raise AgentError("TRACE_TOO_LARGE", 413)
    items = captured + pending
    # Non-native workflows emit only completion receipts, not measured intervals.
    # Native dispatch emits paired events with call_id and has its own measured span.
    receipts = [
        ev
        for ev in row["events"]
        if ev["type"] == "PROGRESS"
        and ev["data"].get("stage") == "tool_completed"
        and "call_id" not in ev["data"]
        and ev["data"].get("tool") in TOOLS
    ]
    faq = next((ev for ev in row["events"] if ev["type"] == "ANSWER" and s.get("faqId")), None)
    if 1 + len(items) + len(tools) + len(receipts) + bool(faq) > MAX_SPANS:
        raise AgentError("TRACE_TOO_LARGE", 413)
    public = dict(
        status=s["status"],
        chatPairs=row["meta"].get("chatPairs", 0),
        chatSummaryPairs=row["meta"].get("chatSummaryPairs", 0),
        chatBytes=row["meta"].get("chatBytes", 0),
        chatMode=row["meta"].get("chatMode", "NONE"),
        steps=s["steps"],
        tools=row["tools"],
        modelCalls=calls,
        budgetTokens=live.get("tokens", row.get("usage", 0)),
        errorCode=s["errorCode"],
    )
    plan = row["meta"].get("responsePlan")
    body = _envelope({**public, "responsePlan": plan} if plan else public)
    status = "UNSET" if s["status"] in ACTIVE else "ERROR" if s["errorCode"] else "OK"
    start = ns(s["createdAt"])
    stop = max(ns(row["events"][-1]["at"]), *(obj.get("end", obj["start"]) for obj in items + tools), start)
    attrs = {
        **public,
        **usage_summary(items, calls),
        "error.code": s["errorCode"],
        "node.status": s["status"],
        "node.type": "STAGE",
        "span.type": "agent_start",
        "model.name": row.get("model"),
        "request.route": s.get("route"),
        "run.model_calls": max(s.get("modelCalls", 0), live.get("calls", 0) - s.get("preparationCalls", 0)),
        "run.preparation_calls": s.get("preparationCalls"),
        "run.background_model_calls": s.get("backgroundModelCalls"),
        "run.e2e_ms": (stop - start) / 1e6,
    }
    if (s.get("executionPolicy") or {}).get("semanticsVersion") == JOINT_VERSION:
        from .joint_recognition import decision

        if prepared := decision(items):
            attrs.update(
                {
                    "preparation.mode": "joint-v1",
                    "preparation.intent": prepared["intent"],
                    "preparation.emotion": prepared["emotion"],
                    "preparation.decision": prepared["outcome"],
                    "preparation.repair_count": int(items[0].get("proposal") == "INCOMPLETE"),
                }
            )
    main = span("agent.run", 0, start, stop, attrs, status)
    main.update(runId=rid, startedAt=s["createdAt"])
    _link(main, body)
    spans = [main]
    prior = {}
    for i, item in enumerate(items, 1):
        fields, result = model_attributes(item)
        spans.append(span("agent.model", i, item["start"], item.get("end", stop), fields, result))
        feedback_dependencies(spans[-1], item.get("context"), prior)
    for index, tool in enumerate(tools, 1):
        result = tool.get("result", "UNSET")
        fields = {
            "tool.name": tool["tool"],
            "tool.call_id": tool.get("call_id"),
            "span.type": "tool_call",
            "node.type": "TOOL",
            "node.status": {"OK": "SUCCEEDED", "ERROR": "FAILED", "UNSET": "RUNNING"}[result],
            "timing.kind": "MEASURED",
        }
        if result != "UNSET":
            fields["tool.success"] = result == "OK"
        if tool["tool"] == "read_skill" and tool.get("skill") in SKILLS:
            fields["skill.name"] = tool["skill"]
        # Tool IDs must not change as more model calls settle.
        spans.append(
            span(
                "agent.tool",
                "tool/" + (tool.get("call_id") or f"legacy/{index}"),
                tool["start"],
                tool.get("end", stop),
                fields,
                result,
            )
        )
    for ev in receipts:
        at = ns(ev["at"])
        fields = {
            "span.type": "tool_call",
            "node.type": "TOOL",
            "node.status": "SUCCEEDED",
            "tool.name": ev["data"]["tool"],
            "tool.success": True,
            "timing.kind": "COMPLETION_ONLY",
        }
        spans.append(span("agent.tool", f"event/{ev['sequence']}", at, at, fields, "OK"))
    if faq:
        at = ns(faq["at"])
        fields = {
            "span.type": "faq_lookup",
            "node.type": "STAGE",
            "node.status": "SUCCEEDED",
            "faq.id": s["faqId"],
            "faq.hit": True,
            "timing.kind": "COMPLETION_ONLY",
        }
        spans.append(span("agent.prepare.faq", "faq", at, at, fields, "OK"))
    for child in spans[1:]:
        if child["status"] != "UNSET":
            _link(child, _metadata(child))
    return spans, body


def record(span):
    a = span["attributes"]
    seconds, nanos = divmod(span["startTimeUnixNano"], 10**9)
    moment = datetime.fromtimestamp(seconds, UTC).replace(microsecond=nanos // 1000)
    rec = dict(
        schema_version="1.0",
        trace_id=span["traceId"],
        span_id=span["spanId"],
        parent_span_id=span["parentSpanId"],
        timestamp=moment.isoformat().replace("+00:00", "Z"),
        task_id=a["task.id"],
        task_scope=a.get("task.scope"),
        run_id=a["run.id"],
        turn_id=a["turn.id"],
        turn_seq=a["run.turn_seq"],
        role=None,
        model=a.get("model.name"),
        model_resolved=None,
        model_version_state="UNKNOWN",
        model_dispatched=a.get("model.dispatched"),
        prompt_id=None,
        prompt_version=None,
        prompt_variant=None,
        prompt_hash=None,
        prompt_effective_hash=None,
        duration_seconds=span["durationNanos"] / 1e9,
        response_time=a["model.response_ms"] / 1000 if "model.response_ms" in a else None,
        token_usage={
            **{key: a.get("model." + key + "_tokens") for key in ("input", "output", "total")},
            "state": a.get("model.usage_state", "UNKNOWN"),
        },
        tool_call=a.get("tool.name"),
        error_type=None,
        error_code=a.get("error.code"),
        result=a.get("node.status", {"OK": "SUCCEEDED", "ERROR": "FAILED"}.get(span["status"], "UNKNOWN")),
        code_state="UNKNOWN",
        execution_state="UNKNOWN",
        fix_attempt=None,
        fix_round=None,
        fix_state="UNKNOWN",
        fix_kind=None,
        fix_round_state="UNKNOWN",
        retry_count=None,
        final_status=a["run.status"],
    )
    for field in (
        "content",
        "prompt_text",
        "tool_input",
        "tool_output",
        "error",
        "code_snippet",
        "execution_result",
    ):
        rec[field] = rec[field + "_ref"] = None
        if field in {"content", "tool_output"} and (field == "content" or "tool.name" in a):
            rec[field + "_ref"] = a.get("detail.output_ref")
            rec[field + "_state"] = a.get("detail.output_state", "NOT_CAPTURED")
        else:
            unsupported = field.startswith("tool_") and "tool.name" not in a
            rec[field + "_state"] = "NOT_APPLICABLE" if unsupported else "NOT_CAPTURED"
    return rec


def otlp(spans):
    def attributes(items):
        pairs = []
        for key, value in items.items():
            if value is None:
                continue
            field = {str: "stringValue", bool: "boolValue", int: "intValue", float: "doubleValue"}.get(
                type(value)
            )
            if field:
                pairs.append({"key": key, "value": {field: str(value) if type(value) is int else value}})
            elif key in {"context.present_slots", "context.slot_bytes", "analysis.predecessor_span_ids"}:
                values = [{"stringValue": text} for text in value]
                pairs.append({"key": key, "value": {"arrayValue": {"values": values}}})
        return pairs

    data = []
    for s in spans:
        obj = {key: s[key] for key in ("traceId", "spanId", "name")}
        if s["parentSpanId"] != "0" * 16:
            obj["parentSpanId"] = s["parentSpanId"]
        obj.update(
            kind=1 if s["kind"] == "INTERNAL" else 3,
            startTimeUnixNano=str(s["startTimeUnixNano"]),
            endTimeUnixNano=str(s["endTimeUnixNano"]),
            attributes=attributes(s["attributes"]),
            status={"code": {"OK": 1, "ERROR": 2, "UNSET": 0}[s["status"]]},
        )
        data.append(obj)
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": attributes({"service.name": "echoagent-python"})},
                "scopeSpans": [{"scope": {"name": "echoagent"}, "spans": data}],
            }
        ]
    }


def archive(root, spans):
    folder = Path(root)
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    path = folder / (spans[0]["traceId"] + ".jsonl")
    # A timed-out filesystem call may finish on its worker thread after a retry starts.
    # Separate mode-0600 files avoid sharing a partially written archive between attempts.
    tmp = NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, suffix=".tmp", delete=False)
    try:
        with tmp:
            for span in spans:
                print(json.dumps(span, ensure_ascii=False), file=tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


async def export(svc, row):
    spans, _ = render(row)
    if svc.settings.trace_dir:
        await asyncio.to_thread(archive, svc.settings.trace_dir, spans)
    if svc.settings.otlp_url:
        body = bytearray()
        async with svc.client.stream("POST", svc.settings.otlp_url, json=otlp(spans), timeout=4) as result:
            result.raise_for_status()
            async for chunk in result.aiter_bytes(MAX_ACK_BYTES):
                if len(body) + len(chunk) > MAX_ACK_BYTES:
                    raise ValueError
                body.extend(chunk)
        if body:
            # OTLP JSON encodes int64 as a string. "0" is success, even with a warning.
            reply = decode_object(body)
            partial = reply.get("partialSuccess", {})
            if not isinstance(partial, dict) or reply.keys() - {"partialSuccess"}:
                raise ValueError
            rejected = partial.get("rejectedSpans", 0)
            if type(rejected) not in (str, int) or not re.fullmatch(r"0|[1-9]\d{0,18}", str(rejected)):
                raise ValueError
            if int(rejected):
                raise AgentError("OTLP_REJECTED")


def _failure(exc):
    """Only local categories cross the outbox boundary. Never copy exception text or class names."""
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "TIMEOUT"
    if isinstance(exc, httpx.HTTPStatusError):
        return "HTTP_STATUS"
    if isinstance(exc, httpx.HTTPError):
        return "TRANSPORT"
    if isinstance(exc, OSError):
        return "FILE_IO"
    if isinstance(exc, AgentError) and exc.code in ("OTLP_REJECTED", "TRACE_TOO_LARGE"):
        return exc.code
    if isinstance(exc, (KeyError, ValueError, TypeError, RecursionError)):
        return "INVALID_DATA"
    return "EXPORT_FAILED"


def _due(entry):
    """Unreadable schedules must not poison sorting or permanently starve later runs."""
    try:
        when = datetime.fromisoformat(entry["next"])
        attempts = entry["attempts"]
        owner = entry["owner"]
        if (
            when.tzinfo is not None
            and type(attempts) is int
            and attempts >= 0
            and isinstance(owner, str)
            and 0 < len(owner) <= 200
        ):
            return when
    except (ValueError, TypeError, KeyError):
        pass
    return None


def replay_version(row):
    # A terminal export is immutable. Compare both the normalized CAS token
    # and the content fingerprint (also available for legacy document rows).
    return fingerprint([getattr(row, "version", None), row])


async def _quarantine(tx, rid, attempts, reason, *, owner=None, row=None):
    failed = datetime.now(UTC).isoformat()
    if row is not None:
        audit = await tx.get(owner, REPLAY, rid) or {}
        count = audit.get("count", 0) if isinstance(audit, dict) else -1
        await tx.put(
            owner,
            REPLAY,
            rid,
            dict(count=count if type(count) is int else -1, version=replay_version(row), failedAt=failed),
        )
    await tx.put(
        *DEAD,
        rid,
        {
            "attempts": attempts,
            "reason": reason,
            "failedAt": failed,
        },
    )
    await tx.delete(*OUTBOX, rid)


async def _deliver(svc, rid, entry):
    # Charge the attempt before I/O so cancellation or a restart cannot reset the bound.
    async with svc.store.transaction() as tx:
        # get() conflates a corrupt JSON null with an entry removed by session deletion.
        if await tx.get_many(*OUTBOX, [rid]) != {rid: entry}:
            return
        if _due(entry) is None:
            await _quarantine(tx, rid, 0, "INVALID_OUTBOX")
            return
        owner, attempts = entry["owner"], entry["attempts"]
        try:
            row = await tx.get(owner, "runs", rid)
        except AgentError as exc:
            # A v2 row can fail verification before the first export attempt.
            # A broken head of the queue must not permanently consume a batch slot.
            if exc.code not in ("STORAGE_CORRUPT", "EVENT_SEQUENCE_CONFLICT", "EVENT_DONE_CONFLICT"):
                raise
            await _quarantine(tx, rid, attempts, "INVALID_DATA")
            return
        except (KeyError, ValueError, TypeError, AttributeError):
            await _quarantine(tx, rid, attempts, "INVALID_DATA")
            return
        if row is None:
            await tx.delete(*OUTBOX, rid)
            return
        if "replayVersion" in entry:
            audit = await tx.get(owner, REPLAY, rid)
            if (
                not isinstance(audit, dict)
                or entry["replayVersion"] != audit.get("version")
                or replay_version(row) != entry["replayVersion"]
            ):
                await _quarantine(tx, rid, attempts, "STALE_REPLAY")
                return
        if attempts >= MAX_ATTEMPTS:
            await _quarantine(tx, rid, attempts, "ATTEMPTS_EXHAUSTED", owner=owner, row=row)
            return
        attempts += 1
        lease = datetime.now(UTC) + timedelta(seconds=EXPORT_TIMEOUT)
        claim = {"owner": owner, "attempts": attempts, "next": lease.isoformat()}
        if "replayVersion" in entry:
            claim["replayVersion"] = entry["replayVersion"]
        await tx.put(*OUTBOX, rid, claim)

    reason = None
    try:
        snapshot = row["snapshot"]
        if snapshot["runId"] != rid or not re.fullmatch("[0-9a-f]{32}", snapshot["traceId"]):
            raise ValueError
        async with asyncio.timeout(EXPORT_TIMEOUT):
            await export(svc, row)
    except Exception as exc:
        reason = _failure(exc)

    async with svc.store.transaction() as tx:
        # Session deletion removes both queues. Never resurrect a stale claim after I/O.
        if await tx.get(*OUTBOX, rid) != claim:
            return
        if reason is None or await tx.get(owner, "runs", rid) is None:
            await tx.delete(*OUTBOX, rid)
        elif attempts >= MAX_ATTEMPTS or reason == "TRACE_TOO_LARGE":
            await _quarantine(tx, rid, attempts, reason, owner=owner, row=row)
        else:
            after = datetime.now(UTC) + timedelta(seconds=2**attempts)
            await tx.put(*OUTBOX, rid, dict(claim, next=after.isoformat()))


async def flush(svc):
    if not hasattr(svc, "_trace_flush"):
        svc._trace_flush = asyncio.Lock()
    if svc._trace_flush.locked():
        return
    async with svc._trace_flush:
        backlog = await svc.store.due(*OUTBOX, limit=BATCH_LIMIT, rotate=True)
        now = datetime.now(UTC)
        batch = []
        for rid, entry in backlog.items():
            due = _due(entry) or datetime.min.replace(tzinfo=UTC)
            if due <= now:
                batch.append((due, rid))
        work = iter(sorted(batch)[:BATCH_LIMIT])

        async def worker():
            for _, rid in work:
                try:
                    await _deliver(svc, rid, backlog[rid])
                except Exception:
                    # A failed storage transaction must not cancel unrelated deliveries.
                    log.warning("Trace outbox transaction failed")

        async with asyncio.TaskGroup() as group:
            for _ in range(min(EXPORT_CONCURRENCY, len(batch))):
                group.create_task(worker())


async def dispatch(svc):
    while True:
        await asyncio.sleep(1)
        try:
            await flush(svc)
        except Exception:
            log.warning("Trace outbox scan failed")
