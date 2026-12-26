"""A run's durable state, evidence, and terminal events change together."""

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from time import time_ns
from uuid import uuid4

from . import chat_window, delivery, evidence_presentation
from .catalog import BASELINE, SKILLS, TOOLS
from .contracts import AgentError, Outcome, model_text
from .model import MAX_CALLS, MAX_TURNS, MODEL_TIMEOUT, TOKEN_LIMIT, usage
from .task_view import ADAPTIVE_VERSION, AUTONOMOUS_VERSION, JOINT_VERSION, SEMANTICS_VERSION, task_view

ACTIVE = {"QUEUED", "RUNNING", "WAITING_OPERATION"}


def stamp():
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def scope_fingerprint(owner, rid, row, scope):
    return fingerprint([owner, rid, row["request"], row["previous"], scope])


def policy(settings, choice, now, deadline):
    # Publish the limits actually enforced by the Python adapter. The hash
    # deliberately excludes credentials, per-request timestamps and user input.
    limits = {
        "schemaVersion": "1",
        "semanticsVersion": SEMANTICS_VERSION,
        "foreground": {
            "maxCalls": MAX_CALLS,
            "tokenLimit": TOKEN_LIMIT,
            "configuredTurns": MAX_TURNS,
            "effectiveTurns": MAX_TURNS,
        },
        "timeouts": {
            "modelMillis": MODEL_TIMEOUT * 1000,
            "runMillis": settings.timeout * 1000,
            "deterministicRouting": not settings.model_first,
        },
        "context": chat_window.policy(),
        "business": {
            "resources": {"contracts": fingerprint(BASELINE), "model": (choice or {}).get("revision")},
            "publishEnabled": settings.allow_publish,
            "preferencesEnabled": settings.share_preferences,
            "liveChatEnabled": settings.live_chat,
            "scopedPreferences": settings.scoped_preferences,
            "feedbackRequireVisual": settings.feedback_require_visual,
        },
    }
    if getattr(settings, "faq_digest", None):
        limits["business"]["resources"]["faq"] = settings.faq_digest
    if settings.model_structured:
        limits["foreground"]["structuredOutputs"] = "v1"
    if settings.model_guided:
        limits["foreground"]["guidedTools"] = True
    if settings.autonomous:
        limits["semanticsVersion"] = AUTONOMOUS_VERSION
        limits["foreground"]["planning"] = "plan-v1"
    if settings.adaptive_preparation:
        limits["semanticsVersion"] = JOINT_VERSION if settings.joint_recognition else ADAPTIVE_VERSION
        limits["foreground"]["adaptivePreparation"] = "v1"
    if settings.joint_recognition:
        limits["foreground"]["jointRecognition"] = {"version": "joint-v1", "repairLimit": 1}
    if settings.share_preferences and settings.memory_embedding_port:
        embedding = [
            settings.memory_embedding_port,
            settings.memory_embedding_model,
            settings.memory_embedding_min_cosine,
        ]
        if settings.memory_embedding_verify_topic:
            embedding.append("verify-topic-v1")
        limits["business"]["preferenceEmbedding"] = fingerprint(embedding)
    if settings.memory_vectors:
        limits["business"]["memoryVectors"] = dict(
            version="memory-vectors-v1", dimensions=settings.memory_embedding_dimensions
        )
    if settings.memory_consolidation:
        limits["business"]["memoryConsolidation"] = "review-v1"
    if settings.chat_summaries:
        from .chat_digest import policy as digest_policy

        limits["context"]["digest"] = digest_policy()
        if settings.generative_digest:
            from .generative_digest import policy as generative_policy

            limits["context"]["generative"] = generative_policy()
    if settings.background_memory:
        limits["business"]["backgroundMemory"] = True
    return {
        **limits,
        "acceptedAt": now,
        "contentHash": fingerprint(limits),
        "windowReason": "RUN",
        "initialDeadline": deadline,
        "effectiveDeadline": deadline,
    }


def event(run, kind, data):
    events = run["events"]
    if (
        len(events) >= 500
        and kind in {"PROGRESS", "TEXT_DELTA"}
        and not (kind == "PROGRESS" and data.get("stage") == "analysis_waiting_auth")
    ):
        return
    if len(events) >= 510 and kind not in {"ANSWER", "CLARIFICATION", "ERROR", "ABORT", "DONE"}:
        return
    events.append(dict(sequence=len(events) + 1, type=kind, data=data, at=stamp()))


def message(run, role, text):
    snap = run["snapshot"]
    return dict(
        id=str(uuid4()),
        runId=snap["runId"],
        role=role,
        at=stamp(),
        text=text,
        sequence=2 * snap["turnSeq"] - int(role == "USER"),
    )


async def load(tx, owner, rid):
    row = await tx.get(owner, "runs", rid)
    if row is None:
        raise AgentError("RUN_NOT_FOUND", 404)
    return row


def record_usage(row):
    live = row.pop("liveMeter", None)
    meter = usage.get()
    if meter is not None and meter.calls:
        live = dict(observations=meter.observations, tokens=meter.tokens, calls=meter.calls)
    if live:
        observations = []
        for obs in live["observations"]:
            observations.append(
                obs if "end" in obs else {**obs, "end": time_ns(), "result": "ERROR", "state": "UNKNOWN"}
            )
        row["observations"] = row.get("observations", []) + observations
        row["usage"] = live["tokens"]
        snap = row["snapshot"]
        snap.update(modelCalls=live["calls"] - snap.get("preparationCalls", 0), totalModelCalls=live["calls"])


async def finish(tx, owner, row, status, reason, code=None):
    s = row["snapshot"]
    if s["status"] not in ACTIVE:
        return
    rid = s["runId"]
    record_usage(row)
    if progress := row.get("compound"):
        progress.update(status=status, reason=code or reason)
        if status != "SUCCEEDED" and "draft" in progress["actions"]:
            await tx.delete(owner, "creator_drafts", rid)
    row.pop("waitingScope", None)
    row.pop("waitingScopeHash", None)
    row.pop("feedbackHash", None)
    if row.pop("graphHash", None) is not None or s["status"] == "RUNNING":
        await tx.delete(owner, "graph_checkpoints", rid)
    delivery = row.pop("deliveryHash", None)
    if delivery or s["status"] == "WAITING_OPERATION":
        await tx.delete(owner, "pending_delivery", rid)
        if progress and status in {"CANCELLED", "FAILED"}:
            if job := await tx.get(owner, "feedback_jobs", rid):
                job.update(phase="FAILED", error_code=code or reason)
                await tx.put(owner, "feedback_jobs", rid, job)
        elif delivery and status in {"SUCCEEDED", "NEEDS_INPUT"}:
            job = await tx.get(owner, "feedback_jobs", rid)
            if not job or job["job_id"] != rid:
                raise AgentError("INVALID_OPERATION_STATE")
            job.update(phase="READY" if status == "SUCCEEDED" else "NEEDS_INPUT", error_code="")
            await tx.put(owner, "feedback_jobs", rid, job)
    s.update(status=status, stopReason=reason, operation=None, errorCode=code)
    if row.pop("streamOpen", False):
        event(row, "TEXT_END", {"step": 1})
    for call in row.get("toolSpans", []):
        if "end" not in call:
            call.update(end=time_ns(), result="ERROR")
    if status == "SUCCEEDED":
        # Only publish accepted final text. A streamed draft may later become a tool call.
        meter = usage.get()
        text = s["answer"]["text"]
        if meter and meter.final_stream == text:
            # Keep the frame complete even with large answers.
            step = {"step": s["steps"]}
            event(row, "TEXT_START", step)
            capacity = max(1, 500 - len(row["events"]))
            width = max(80, (len(text) + capacity - 1) // capacity)
            for offset in range(0, len(text), width):
                event(row, "TEXT_DELTA", {**step, "text": text[offset : offset + width]})
            event(row, "TEXT_END", step)
        event(row, "ANSWER", s["answer"])
        row["messages"].append(message(row, "ASSISTANT", model_text(s["answer"])))
    elif status == "NEEDS_INPUT":
        event(row, "CLARIFICATION", {"message": s["clarification"]})
        row["messages"].append(message(row, "ASSISTANT", s["clarification"]))
    elif status == "CANCELLED":
        event(row, "ABORT", {"reason": reason.lower()})
    else:
        event(row, "ERROR", {"code": code})
    event(row, "DONE", {"run_id": rid, "status": status, "stop_reason": reason})
    if row.pop("workerRoute", None):
        await tx.delete(owner, "worker_routes", rid)
    await tx.put(owner, "runs", rid, row)
    await tx.delete("_", "active", rid)
    if row.get("exportTrace"):
        await tx.put("_", "trace_outbox", rid, {"owner": owner, "attempts": 0, "next": stamp()})


class Ledger:
    def __init__(self, store, settings):
        self.store, self.settings = store, settings
        self.grants = None

    async def admit(self, p, body, key, choice=None):
        o = p.owner
        digest = fingerprint(body)

        async def admit_local(tx, body, choice):
            await tx.guard_owner(o)
            if key and (old := await tx.get(o, "keys", key)):
                if old["hash"] != digest:
                    # Pre-R11 explicit null titles were omitted by exclude_none.
                    # Match that precise older body without changing stored hashes.
                    page = dict(body.get("context") or {})
                    if page.pop("videoTitle", None) != "" or old["hash"] != fingerprint(
                        {**body, "context": page}
                    ):
                        raise AgentError("IDEMPOTENCY_CONFLICT", 409)
                return await load(tx, o, old["id"]), False
            if callable(choice):
                choice = choice()
            prev = None
            sid = body.get("sessionId")
            reply = body.get("replyToRunId")
            if sid:
                seq = await tx.get(o, "sessions", sid)
                if not seq:
                    raise AgentError("SESSION_NOT_FOUND", 404)
                prev = await load(tx, o, seq["runs"][-1])
                # Foreign history is readable, not a Python clarification or execution checkpoint.
                if "javaHistory" in prev:
                    raise AgentError("HISTORY_READ_ONLY", 409)
            else:
                if reply:
                    raise AgentError("INVALID_REQUEST")
                sid = str(uuid4())
                seq = {"runs": []}
            if reply:
                if prev["snapshot"]["runId"] != reply or prev["snapshot"]["status"] != "NEEDS_INPUT":
                    raise AgentError("CLARIFICATION_CONFLICT", 409)
                if datetime.fromisoformat(prev["events"][-1]["at"]) + timedelta(hours=24) <= datetime.now(
                    UTC
                ):
                    raise AgentError("CLARIFICATION_CONFLICT", 409)
                page = prev["request"].get("context")
                if page:
                    if body.get("context", page)["videoId"] != page["videoId"]:
                        raise AgentError("CLARIFICATION_CONFLICT", 409)
                    body.setdefault("context", page)
            if prev:
                await finish(tx, o, prev, "CANCELLED", "SUPERSEDED")
            if (
                len(await tx.queue_owners("_", "active", self.settings.max_pending))
                >= self.settings.max_pending
            ):
                raise AgentError("CAPACITY_EXCEEDED", 429)
            rid = str(uuid4())
            now = stamp()
            deadline = (datetime.fromisoformat(now) + timedelta(seconds=self.settings.timeout)).isoformat()
            snap = dict(
                executionPolicy=policy(self.settings, choice, now, deadline),
                runId=rid,
                sessionId=sid,
                turnSeq=len(seq["runs"]) + 1,
                status="QUEUED",
                createdAt=now,
                steps=0,
                answer=None,
                clarification=None,
                errorCode=None,
                traceId=uuid4().hex,
                stopReason=None,
                modelCalls=0,
                route=None,
                faqId=None,
                faqVersion=None,
                preparation=None,
                task=None,
                preparationCalls=0,
                totalModelCalls=0,
                operation=None,
                backgroundModelCalls=0,
            )
            from .memory import settings as memory_settings

            memory = await memory_settings(tx, o)
            row = dict(
                snapshot=snap,
                memorySequence=memory["sequence"],
                memoryEpochs=[memory["consentEpoch"], memory["eraseEpoch"]]
                if memory["mode"] != "OFF"
                else None,
                allowAutoMemory=memory["autoExtract"] and memory["mode"] == "ON",
                request=body,
                previous=seq["runs"][-1] if prev else None,
                key=key,
                events=[],
                meta={},
                evidence=[],
                tools=[],
                choice=choice,
                exportTrace=bool(self.settings.trace_dir or self.settings.otlp_url),
                model=choice["model"] if choice else self.settings.model_name,
                deadline=deadline,
            )
            row["messages"] = [message(row, "USER", body["message"])]
            if self.grants:
                row["workerRoute"] = True
                await self.grants.issue(tx, p, "run", rid, deadline)
            event(row, "PROGRESS", {"stage": "queued", "run_id": rid})
            if choice:
                event(row, "MODEL_SELECTED", choice)
            seq["runs"].append(rid)
            if tx.normalized:
                await tx.add_run(o, row, digest)
            else:
                await tx.put(o, "sessions", sid, seq)
                if key:
                    await tx.put(o, "keys", key, {"hash": digest, "id": rid})
                await tx.put(o, "runs", rid, row)
            await tx.put(o, "traces", snap["traceId"], {"id": rid})
            await tx.put("_", "active", rid, {"owner": o, "deadline": row["deadline"]})
            return row, True

        # Only admission is replayable. No provider, bridge, or scheduling
        # side effects may be added to this callback.
        return await self.store.run_local(lambda tx: admit_local(tx, dict(body), choice))

    async def update_active(self, owner, rid, change):
        async with self.store.transaction() as tx:
            row = await load(tx, owner, rid)
            if row["snapshot"]["status"] not in {"RUNNING", "WAITING_OPERATION"}:
                raise AgentError("RUN_INACTIVE")
            change(row)
            await tx.put(owner, "runs", rid, row)

    async def planning(self, task, mode, *, intent=None, reason=None):
        """One internal decision per experiment run. No prompts, proposed fields or credentials."""

        def apply(row):
            if row["snapshot"]["status"] != "RUNNING" or "planning" in row:
                raise AgentError("INVALID_OPERATION_STATE")
            row["planning"] = dict(mode=mode, intent=intent, reason=reason)
            # Model.propose labels the observation after transport metering has finished.
            if (meter := usage.get()) and meter.calls:
                row["liveMeter"] = dict(
                    tokens=meter.tokens, calls=meter.calls, observations=meter.observations
                )

        await self.update_active(task.principal.owner, task.run_id, apply)

    async def audit(self, owner, rid, meter):
        def apply(row):
            # Persist the reservation before provider dispatch, even when
            # another request cancels this run before the response arrives.
            row["liveMeter"] = dict(tokens=meter.tokens, calls=meter.calls, observations=meter.observations)
            if meter.preparing:
                row["snapshot"]["preparationCalls"] = meter.calls

        await self.update_active(owner, rid, apply)

    async def text(self, owner, rid, chunk):
        def apply(row):
            if (
                row["snapshot"]["status"] != "RUNNING"
                or row["request"].get("context")
                or row.get("toolSpans")
            ):
                raise AgentError("INVALID_LIVE_REQUEST")
            if not row.get("streamOpen"):
                event(row, "TEXT_START", {"step": 1})
                row["streamOpen"] = True
            event(row, "TEXT_DELTA", {"step": 1, "text": chunk})

        await self.update_active(owner, rid, apply)

    async def tool(self, owner, rid, name, phase, call_id=None, *, skill=None):
        if phase == "start":
            call_id = uuid4().hex
        if name not in TOOLS or phase not in ("start", "success", "error"):
            raise AgentError("INVALID_TOOL_CALL")

        def apply(row):
            calls = row.setdefault("toolSpans", [])
            if phase == "start":
                if len(calls) >= 100:
                    raise AgentError("STEP_LIMIT")
                calls.append(dict(tool=name, start=time_ns(), call_id=call_id))
                stage = "tool"
            else:
                pending = next(
                    (
                        v
                        for v in calls
                        if v["tool"] == name and v.get("call_id") == call_id and "end" not in v
                    ),
                    None,
                )
                if pending is None:
                    raise AgentError("INVALID_TOOL_CALL")
                pending.update(end=time_ns(), result="OK" if phase == "success" else "ERROR")
                if name == "read_skill" and phase == "success" and skill in SKILLS:
                    pending["skill"] = skill
                stage = "tool_completed" if phase == "success" else "tool_failed"
            event(row, "PROGRESS", dict(stage=stage, tool=name, call_id=call_id))

        await self.update_active(owner, rid, apply)
        return call_id

    async def transition(self, owner, rid, before, after, phase=None, *, initial_job=None, resolved=None):
        async with self.store.transaction() as tx:
            row = await load(tx, owner, rid)
            s = row["snapshot"]
            if s["status"] != before:
                return None
            if resolved is not None:
                if (before, after) != ("RUNNING", "WAITING_OPERATION") or resolved.run_id != rid:
                    raise AgentError("INVALID_OPERATION_STATE")
                # Persist the selected clause and public inputs, never the Task,
                # principal, previous evidence or model conversation.
                scope = resolved.read_scope()
                if resolved.published_at is not None:
                    scope["published_at"] = resolved.published_at
                row["waitingScope"] = scope
                row["waitingScopeHash"] = scope_fingerprint(owner, rid, row, scope)
            s["status"] = after
            row["phase"] = phase
            if phase == "waiting_auth":
                # A delayed authorization response must not release a later pause.
                row["authGeneration"] = row.get("authGeneration", 0) + 1
                if self.settings.worker_leases:
                    await tx.put("_", "active", rid, dict(owner=owner, deadline=row["deadline"], paused=True))
                record_usage(row)
            if after == "WAITING_OPERATION":
                s["operation"] = dict(id=rid, kind="feedback-analysis", deadline=row["deadline"])
            else:
                s["operation"] = None
            if phase == "waiting_auth":
                job = await tx.get(owner, "feedback_jobs", rid) or {}
                event(
                    row,
                    "PROGRESS",
                    dict(
                        stage="analysis_waiting_auth",
                        phase="WAITING_AUTH",
                        **{k: job.get(k, 0) for k in ("completed_work", "model_calls", "charged_tokens")},
                    ),
                )
            else:
                event(row, "PROGRESS", dict(stage=phase or after.lower(), run_id=rid))
            if initial_job is None:
                await tx.put(owner, "runs", rid, row)
            else:
                # A native plan has already frozen the feedback request. Commit
                # it with the handoff, before waiting for an operation slot.
                from .feedback.stores import checked_job, save_job

                if (
                    (before, after) != ("RUNNING", "WAITING_OPERATION")
                    or initial_job["job_id"] != rid
                    or await checked_job(tx, owner, rid, row) is not None
                ):
                    raise AgentError("INVALID_OPERATION_STATE")
                await save_job(tx, owner, rid, row, initial_job)
            return row

    async def stop(self, owner, rid, cancel=False, code=None):
        async with self.store.transaction() as tx:
            row = await load(tx, owner, rid)
            reason = (
                code
                if code
                in {
                    "DEADLINE_EXCEEDED",
                    "MODEL_CALL_BUDGET_EXCEEDED",
                    "MODEL_TOKEN_BUDGET_EXCEEDED",
                    "STEP_LIMIT",
                    "ADAPTER_TIMEOUT",
                }
                else "ERROR"
            )
            await finish(
                tx,
                owner,
                row,
                "CANCELLED" if cancel else "FAILED",
                "USER_CANCELLED" if cancel else reason,
                code,
            )
            return row["snapshot"]

    async def deliver(self, p, rid, out: Outcome, calls, tokens, staged=None):
        async with self.store.transaction() as tx:
            row = await load(tx, p.owner, rid)
            s = row["snapshot"]
            if s["status"] != "RUNNING" and not (
                s["status"] == "WAITING_OPERATION" and row.get("phase") == "resuming"
            ):
                return
            if datetime.now(UTC) >= datetime.fromisoformat(row["deadline"]):
                return await finish(tx, p.owner, row, "FAILED", "DEADLINE_EXCEEDED", "DEADLINE_EXCEEDED")
            if "compound" in row:
                from .compound_delivery import verify

                await verify(tx, p.owner, rid, row, out, calls, tokens)
            elif "compound" in out.meta:
                raise AgentError("INVALID_EVIDENCE")
            elif "deliveryHash" in row or "feedbackHash" in row:
                from .feedback.stores import verify_handoff

                await verify_handoff(tx, p.owner, rid, row, out, calls, tokens)
            publication = replace(out, artifacts=staged) if staged is not None else out
            delivery.validate(publication, principal=p, run_id=rid)
            if grants := out.meta.get("historyMemory"):
                from .message_visibility import Visibility

                await Visibility(tx, p.owner).validate(grants)
            if refs := out.meta.get("memoryRefs"):
                from .memory import validate_refs

                await validate_refs(tx, p.owner, refs)
            if guard := out.meta.get("chatDigest"):
                from .chat_digest import validate

                await validate(tx, p.owner, s["sessionId"], guard)
            if overview := out.meta.get("memoryOverview"):
                from .memory import settings as memory_settings

                conf = await memory_settings(tx, p.owner)
                if conf["mode"] == "OFF" or overview != [
                    conf["sequence"],
                    conf["consentEpoch"],
                    conf["eraseEpoch"],
                ]:
                    raise AgentError("MEMORY_CONTEXT_CHANGED", 409)
            row.update(meta=out.meta, tools=out.tools, usage=tokens)
            s.update(
                route=out.route,
                steps=len(out.tools),
                faqId=out.meta.get("faqId"),
                faqVersion=out.meta.get("faqVersion"),
                modelCalls=calls - s.get("preparationCalls", 0),
                totalModelCalls=calls,
            )
            completed = [v["tool"] for v in row.get("toolSpans", []) if "end" in v]
            for tool in out.tools:
                if tool in completed:
                    completed.remove(tool)
                else:
                    event(row, "PROGRESS", dict(stage="tool_completed", tool=tool))
            vid = out.meta.get("videoId")
            ids = [int(vid)] if vid else []
            scope = dict(
                tenantId=p.tenant,
                userId=p.user,
                videoIds=[] if out.meta.get("readable") else ids,
                readableVideoIds=ids,
                authorizationRef="",
            )
            eids = []
            for i, fact in enumerate(out.evidence, 1):
                eid = str(fact.get("id") or f"e{i}")
                eids.append(eid)
                row["evidence"].append(dict(fact, id=eid, runId=rid, owner=scope))
            if not out.clarification:
                await delivery.validate_draft(tx, p, rid, row)
            if s["status"] == "RUNNING":
                from .checkpoints import verify_decision

                await verify_decision(tx, p.owner, rid, row, out)
            if out.clarification:
                s["clarification"] = out.clarification
                return await finish(tx, p.owner, row, "NEEDS_INPUT", "CLARIFICATION")
            s["task"] = await task_view(tx, p, row)
            s["answer"] = dict(
                text=out.text, evidenceIds=eids, dataNotes=evidence_presentation.notes(row["evidence"])
            )
            if "search_feedback" in out.tools and "read_report" in out.tools:
                s["answer"]["userOnlyText"] = True
            for item in publication.artifacts:
                if item.get("mediaType") == "text/html" and item["id"].startswith("rp_"):
                    event(
                        row,
                        "ARTIFACT_READY",
                        dict(
                            artifact_id=item["id"],
                            media_type="text/html",
                            url=f"/api/agent/runs/{rid}/reports/{item['id']}",
                        ),
                    )
                if ref := item.get("_private"):
                    await tx.delete("_", "object_gc", ref["key"])
            await tx.put(p.owner, "artifacts", rid, {"items": publication.artifacts})
            reason = "FAQ_ANSWER" if out.route == "FAQ" else "TOOL_DELIVERY" if out.artifacts else "ANSWER"
            await finish(tx, p.owner, row, "SUCCEEDED", reason)
            if consent := out.meta.get("extract"):
                from .memory import extract

                if not await extract(
                    tx,
                    p.owner,
                    rid,
                    *consent,
                    consolidate=self.settings.memory_consolidation and self.settings.background_memory,
                ):
                    raise AgentError("MEMORY_CONTEXT_CHANGED", 409)
            elif (
                row.get("allowAutoMemory") and out.meta.get("plainChat") and not row["request"].get("context")
            ):
                if self.settings.background_memory:
                    from .memory_queue import enqueue

                    await enqueue(tx, p.owner, row)
                else:
                    from .memory import extract

                    await extract(tx, p.owner, rid, *row["memoryEpochs"])

    async def delete_session(self, o, sid):
        from .memory_sources import remove_session

        async with self.store.transaction() as tx:
            seq = await tx.get(o, "sessions", sid)
            if not seq:
                raise AgentError("SESSION_NOT_FOUND", 404)
            await remove_session(tx, o, sid, set(seq["runs"]))
            await tx.delete(o, "chat_digest", sid)
            for rid in seq["runs"]:
                row = await load(tx, o, rid)
                for pid in row["meta"].get("javaProjections", {}):
                    await tx.delete(o, "java_projection", pid)
                await tx.delete("_", "active", rid)
                await tx.delete("_", "trace_outbox", rid)
                await tx.delete("_", "trace_dead_letter", rid)
                await tx.delete(o, "trace_replay", rid)
                await tx.delete("_", "memory_pending", rid)
                await tx.delete(o, "traces", row["snapshot"]["traceId"])
                if row["key"] and not tx.normalized:
                    await tx.delete(o, "keys", row["key"])
                from .objects import enqueue_delete

                await enqueue_delete(tx, o, rid)
                draft = await tx.get(o, "creator_drafts", rid)
                if draft and draft.get("state") == "PUBLISHING":
                    raise AgentError("DRAFT_CONFLICT", 409)
                for ns in (
                    "creator_drafts",
                    "runs",
                    "artifacts",
                    "feedback_jobs",
                    "pending_delivery",
                    "graph_checkpoints",
                    "memory_jobs",
                    "continuations",
                ):
                    await tx.delete(o, ns, rid)
            for key, part in (await tx.scan(o, "feedback_chunks")).items():
                if part.get("job") in seq["runs"]:
                    await tx.delete(o, "feedback_chunks", key)
            if not tx.normalized:
                await tx.delete(o, "sessions", sid)
