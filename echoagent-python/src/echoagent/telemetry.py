"""TraceEnvelope 1.1 and analysis record 1.0. Attribution only, no body capture."""

import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from .ledger import ACTIVE


def ns(iso):
    dt = datetime.fromisoformat(iso)
    return int(dt.timestamp()) * 10**9 + dt.microsecond * 1000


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
            "turn.id": rid,
        }
        return dict(
            schemaVersion="1.1",
            eventId=str(uuid5(NAMESPACE_URL, tid + sid)),
            serviceName="echoagent-python",
            serviceVersion="0.4.0",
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

    public = dict(
        status=s["status"],
        chatPairs=row["meta"].get("chatPairs", 0),
        steps=s["steps"],
        tools=row["tools"],
        modelCalls=s["totalModelCalls"],
        budgetTokens=row.get("usage", 0),
        errorCode=s["errorCode"],
    )
    body = json.dumps(public, sort_keys=True, separators=(",", ":")).encode()
    status = "UNSET" if s["status"] in ACTIVE else "ERROR" if s["errorCode"] else "OK"
    attrs = {
        **public,
        "error.code": s["errorCode"],
        "node.status": s["status"],
        "model.name": row.get("model"),
    }
    main = span("agent.run", 0, ns(s["createdAt"]), ns(row["events"][-1]["at"]), attrs, status)
    main.update(
        runId=rid,
        startedAt=s["createdAt"],
        payload=dict(direction="output", bytes=len(body), sha=hashlib.sha256(body).hexdigest()),
    )
    spans = [main]
    for i, item in enumerate(row.get("observations", [])[:1999], 1):
        fields = {
            "model.name": item["model"],
            "model.dispatched": True,
            "model.usage_state": item["state"],
            "model.input_tokens": item.get("prompt_tokens"),
            "model.output_tokens": item.get("completion_tokens"),
            "model.total_tokens": item.get("total"),
            "model.response_ms": (item["end"] - item["start"]) / 1e6,
        }
        spans.append(span("agent.model", i, item["start"], item["end"], fields, item["result"]))
    for tool in row.get("toolSpans", []):
        spans.append(
            span(
                "agent.tool",
                len(spans),
                tool["start"],
                tool.get("end", tool["start"]),
                {"tool.name": tool["tool"]},
                tool.get("result", "UNSET"),
            )
        )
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
        task_scope=None,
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
        rec[field + "_state"] = "NOT_APPLICABLE" if field.startswith("tool_") else "NOT_CAPTURED"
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
    tmp = path.with_suffix(".tmp")
    with os.fdopen(
        os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600), "w"
    ) as fp:
        for span in spans:
            print(json.dumps(span, ensure_ascii=False), file=fp)
        fp.flush()
        os.fsync(fp.fileno())
    os.replace(tmp, path)


async def export(svc, row):
    spans, _ = render(row)
    if svc.settings.trace_dir:
        await asyncio.to_thread(archive, svc.settings.trace_dir, spans)
    if svc.settings.otlp_url:
        result = await svc.client.post(svc.settings.otlp_url, json=otlp(spans), timeout=4)
        result.raise_for_status()
        if result.content and result.json().get("partialSuccess", {}).get("rejectedSpans"):
            raise RuntimeError("Incomplete trace delivery")


async def flush(svc):
    from datetime import timedelta

    backlog = await svc.store.scan("_", "trace_outbox")
    now = datetime.now(UTC)
    for rid, entry in sorted(backlog.items(), key=lambda row: row[1]["next"])[:128]:
        if datetime.fromisoformat(entry["next"]) > now:
            continue
        row = await svc.store.get(entry["owner"], "runs", rid)
        try:
            if row is not None:
                await export(svc, row)
        except Exception:
            attempts = entry["attempts"] + 1
            after = now + timedelta(seconds=min(300, 2 ** min(attempts, 9)))
            await svc.store.replace(
                "_", "trace_outbox", rid, entry, dict(entry, attempts=attempts, next=after.isoformat())
            )
        else:
            await svc.store.delete("_", "trace_outbox", rid)


async def dispatch(svc):
    while True:
        await asyncio.sleep(1)
        await flush(svc)
