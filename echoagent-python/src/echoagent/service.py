"""Application lifecycle. The database owns terminal state, tasks own capacity."""

import asyncio
import logging
from datetime import UTC, datetime
from uuid import uuid4

import httpx

from . import adaptive_metric, feedback, history, memory_queue, preparation, telemetry, workflow
from .business import SHANGHAI, Business
from .checkpoints import ForegroundSaver
from .contracts import AgentError, Task, model_text
from .ledger import ACTIVE, Ledger, fingerprint, policy, scope_fingerprint
from .message_visibility import Visibility, guarded
from .model import Usage, usage
from .objects import Vault, verify_staged
from .registry import Registry
from .sse_broker import make_broker
from .store import Store
from .targets import VideoAccess
from .task_view import EXPERIMENTS, PROJECTED, task_view
from .video import start_workers, stop_workers
from .worker_lease import WorkerLeases

log = logging.getLogger(__name__)


def _expired(meta):
    if "javaExpiresAt" not in meta:
        return False
    try:
        return datetime.now(UTC) >= datetime.fromisoformat(meta["javaExpiresAt"])
    except (ValueError, TypeError):
        raise AgentError("STORAGE_CORRUPT", 409) from None


async def _document_page(tx, owner, sid, before):
    session = await tx.get(owner, "sessions", sid)
    if not session:
        raise AgentError("SESSION_NOT_FOUND", 404)
    ids = session["runs"]
    # The first sequence of turn n is 2n-1. Failed or active turns may
    # have only this one message. Preserve sequence gaps across pages.
    end = min(len(ids), before // 2)
    page, rows = [], {}
    while end > 0 and len(page) < 50:
        start = max(0, end - (50 - len(page) + 1) // 2)
        batch = await tx.get_many(owner, "runs", ids[start:end])
        for index in range(end - 1, start - 1, -1):
            rid = ids[index]
            row = batch.get(rid)
            if not row or row["snapshot"]["turnSeq"] != index + 1:
                raise AgentError("STORAGE_CORRUPT", 409)
            if _expired(row["meta"]):
                continue
            for msg in reversed(row["messages"]):
                if msg["sequence"] < before and len(page) < 50:
                    rows[rid] = row
                    page.append(msg)
        end = start
    return page[::-1], rows


class Service:
    def __init__(self, settings, transport=None):
        self.settings = settings
        self.store = Store(
            settings.database,
            normalized=settings.storage_normalized,
            pooled=settings.storage_pooled,
            # A combined website instance owns non-transferable in-memory
            # identities. Only split roles have a credential handoff channel.
            cohort="leases-v1"
            if settings.worker_leases and not (settings.process_role == "all" and settings.bridge_url)
            else uuid4().hex,
        )
        self.sse = make_broker(settings.sse_redis_url)
        self.store.on_run_commit = self.sse.notify
        self.leases = WorkerLeases(self.store, settings.worker_leases)
        if settings.worker_leases:
            self.store.before_begin = self.leases.lock_owner
            self.store.before_commit = self.leases.fence_writes
        self.grants = None
        self.dispatcher = None
        self.vault = Vault(self.store, settings)
        self.ledger = Ledger(self.store, settings)
        self.client = httpx.AsyncClient(
            transport=transport, follow_redirects=False, trust_env=False, timeout=15
        )
        self.bridge = Business(settings.bridge_url, self.client)
        self.registry = Registry(self.client, settings)
        self.allow_publish = settings.allow_publish
        self.graph = workflow.build()
        self.saver = ForegroundSaver(self.store)
        self.foreground = workflow.build(self.saver)
        self.background = set()
        self.slots = asyncio.Semaphore(settings.workers)
        self.operations = asyncio.Semaphore(settings.workers)
        self.streams = asyncio.Semaphore(64)
        self.inflight = {}
        self._renewals = {}
        self.watch = None
        self.memory_worker = None

    @property
    def model(self):
        return self.registry.model

    def spawn(self, coro):
        task = asyncio.create_task(coro)
        self.background.add(task)

        def done(t):
            self.background.discard(t)
            if not t.cancelled() and (error := t.exception()):
                log.error("Background operation failed [%s]", type(error).__name__)

        task.add_done_callback(done)
        return task

    async def start(self):
        await self.store.start()
        if await self.store.get("_rollout", "schema", "origins") is not None:
            raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
        # A test principal must never acquire live history through a reused database.
        binding = {"site": fingerprint(self.bridge.base_url or "isolated-demo")}
        if not await self.store.replace("_", "schema", "site", None, binding):
            if await self.store.get("_", "schema", "site") != binding:
                raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
        await self.vault.bind()
        await self.sse.start()
        if self.settings.process_role != "all" and self.bridge.base_url:
            from .worker_grants import Grants

            self.grants = Grants(self)
            if self.settings.process_role == "api":
                await self.grants.start()
                self.ledger.grants = self.grants
        if self.settings.process_role == "api":
            return
        if self.settings.background_memory:
            self.memory_worker = self.spawn(
                memory_queue.worker(
                    self.store, leases=self.leases, consolidate=self.settings.memory_consolidation
                )
            )
        else:
            while (
                await memory_queue.drain(self.store, enabled=False, leases=self.leases)
                == memory_queue.MAX_BATCH
            ):
                pass
        if (
            self.settings.worker_leases
            and self.settings.storage_pooled
            and (self.settings.process_role == "worker" or not self.bridge.base_url)
        ):
            from .worker_runtime import dispatch

            self.dispatcher = self.spawn(dispatch(self))
        else:
            await self.recover()
        self.feedback_warmer = feedback.start_warmer(self)
        await start_workers(self)
        self.watch = self.spawn(self.expire())
        if self.settings.trace_dir or self.settings.otlp_url:
            self.exporter = self.spawn(telemetry.dispatch(self))

    async def close(self):
        if self.dispatcher:
            self.dispatcher.cancel()
        # Finish outstanding database statements before closing the single connection.
        if self.watch:
            self.watch.cancel()
        if self.memory_worker:
            self.memory_worker.cancel()
        if exporter := getattr(self, "exporter", None):
            exporter.cancel()
        if warmer := getattr(self, "feedback_warmer", None):
            warmer.cancel()
        await stop_workers(self)
        pending = list(self.background)
        if pending:
            _, unfinished = await asyncio.wait(pending, timeout=2)
            for worker in unfinished:
                worker.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        if getattr(self, "exporter", None):
            try:
                async with asyncio.timeout(2):
                    await telemetry.flush(self)
            except Exception:
                # An optional exporter must not prevent transport and storage shutdown.
                log.warning("Trace flush failed during shutdown")
        if self.grants:
            await self.grants.close()
        await self.sse.close()
        await self.client.aclose()
        await self.store.close()

    async def expire(self):
        sweep_at = 0
        while True:
            await asyncio.sleep(1)
            if self.vault.backend and asyncio.get_running_loop().time() >= sweep_at:
                await self.vault.sweep()
                sweep_at = asyncio.get_running_loop().time() + 60
            for rid, info in (await self.store.due("_", "active", rotate=True)).items():
                if datetime.fromisoformat(info["deadline"]) <= datetime.now(UTC):
                    try:
                        await self.ledger.stop(info["owner"], rid, code="DEADLINE_EXCEEDED")
                    except AgentError as e:
                        if e.code != "RUN_NOT_FOUND":
                            raise

    def restore(self, row):
        accepted = row["snapshot"].get("executionPolicy")
        if (
            self.settings.autonomous
            or self.settings.adaptive_preparation
            or (isinstance(accepted, dict) and accepted.get("semanticsVersion") in EXPERIMENTS)
        ):
            # No compatibility downgrade for a paid experiment or upgrade of a legacy queue.
            current = policy(self.settings, row.get("choice"), None, None)
            if (
                not isinstance(accepted, dict)
                or accepted.keys() != current.keys()
                or any(accepted[k] != v for k, v in current.items() if v is not None)
            ):
                raise AgentError("EXECUTION_POLICY_CHANGED", 409)
            if row["snapshot"]["status"] == "QUEUED" and (
                row.get("liveMeter") or row.get("planning") or row.get("toolSpans")
            ):
                raise AgentError("RUNNER_LOST", 409)
            return self.registry.restore(row)
        model = self.registry.restore(row)
        if isinstance(accepted, dict) and accepted.get("semanticsVersion"):
            now = policy(self.settings, row.get("choice"), None, None)
            # Never plan a queued legacy request with a new intent policy.
            # Frozen reads, completed answers and sealed jobs skip preparation.
            legacy = accepted["semanticsVersion"] in (
                "echovideo-python-v2",
                "echovideo-python-v3",
                "echovideo-python-v4",
                "echovideo-python-v7",
                "echovideo-python-v7.1",
                "echovideo-python-v8",
            )
            if legacy and row["snapshot"]["status"] == "QUEUED":
                raise AgentError("EXECUTION_POLICY_CHANGED", 409)
            if legacy and row["snapshot"]["status"] == "WAITING_OPERATION" and not row.get("feedbackHash"):
                raise AgentError("EXECUTION_POLICY_CHANGED", 409)
            if accepted["semanticsVersion"] in (
                "echovideo-python-v4",
                "echovideo-python-v7",
                "echovideo-python-v7.1",
                "echovideo-python-v8",
            ):
                now["semanticsVersion"] = accepted["semanticsVersion"]
            # A completed projection is not re-executed when a sealed job or
            # checkpoint resumes. Never silently upgrade a queued chat.
            prior = {"projectionVersion": "echovideo-v4", "recentMessages": 8, "chatBytes": 6000}
            if accepted.get("context") == prior and row["snapshot"]["status"] != "QUEUED":
                now["context"] = prior
            if (
                accepted["semanticsVersion"] in ("echovideo-python-v2", "echovideo-python-v3")
                and not self.settings.feedback_require_visual
            ):
                # Older admissions did not require visual confirmation.
                now["semanticsVersion"] = "echovideo-python-v3"
                now["context"] = {"projectionVersion": "echovideo-v2", "recentMessages": 2}
                now["business"].pop("feedbackRequireVisual")
            if (
                now["semanticsVersion"] == "echovideo-python-v3"
                and accepted["semanticsVersion"] == "echovideo-python-v2"
                and not (self.settings.live_chat or self.settings.scoped_preferences)
            ):
                # Old runs never opted in to immediate text delivery.
                now["semanticsVersion"] = accepted["semanticsVersion"]
                now["business"].pop("liveChatEnabled")
                now["business"].pop("scopedPreferences")
            if any(
                accepted.get(k) != now[k]
                for k in ("semanticsVersion", "foreground", "business", "timeouts", "context")
            ):
                raise AgentError("EXECUTION_POLICY_CHANGED", 409)
        else:
            raise AgentError("EXECUTION_POLICY_CHANGED", 409)
        return model

    async def recover(self):
        demo = {}
        if not self.bridge.base_url:
            for token in ("demo", "demo-alice", "demo-bob", "other"):
                p = await self.bridge.principal(token)
                demo[p.owner] = p
        async for rid, info in self.store.pending_runs():
            owner = info["owner"]
            row = await self.store.get(owner, "runs", rid)
            status = row["snapshot"]["status"]
            try:
                self.restore(row)
            except AgentError as exc:
                await self.ledger.stop(owner, rid, code=exc.code)
                continue
            if datetime.fromisoformat(row["deadline"]) <= datetime.now(UTC):
                await self.ledger.stop(owner, rid, code="DEADLINE_EXCEEDED")
            elif status == "WAITING_OPERATION" and row.get("compound"):
                # A standalone job recovery would publish a prefix as the whole answer.
                await self.ledger.stop(owner, rid, code="OPERATION_RESULT_UNKNOWN")
            elif status == "WAITING_OPERATION":
                await feedback.recover(self, owner, rid, row, demo)
            elif status == "RUNNING":
                if not row.get("graphHash"):
                    reserved = (self.settings.worker_leases or self.settings.adaptive_preparation) and (
                        row.get("liveMeter") or row.get("toolSpans") or row.get("planning")
                    )
                    await self.ledger.stop(
                        owner, rid, code="OPERATION_RESULT_UNKNOWN" if reserved else "RUNNER_LOST"
                    )
                    continue
                try:
                    await self.saver.latest(owner, rid)
                except AgentError as exc:
                    await self.ledger.stop(owner, rid, code=exc.code)
                    continue
                if owner in demo:
                    self.schedule(demo[owner], rid)
                elif row.get("phase") != "awaiting_identity":
                    await self.ledger.transition(owner, rid, status, status, "awaiting_identity")
            elif status == "QUEUED" and owner in demo:
                self.schedule(demo[owner], rid)
            elif status == "QUEUED" and row.get("key"):
                if row.get("phase") != "awaiting_identity":
                    await self.ledger.transition(owner, rid, status, status, "awaiting_identity")
            else:
                await self.ledger.stop(owner, rid, code="AUTH_CONTEXT_EXPIRED")

    def reconnect(self, p, row, *, retry=False):
        # The caller has authenticated again and loaded this owner's row.
        # A subscription may resume a read or delivery. A queued request
        # could still spend a model call, so it needs the same POST and key.
        snap = row["snapshot"]
        if row.get("phase") != "awaiting_identity" or snap["runId"] in self.inflight:
            return
        if self.settings.process_role == "api":
            return
        if snap["status"] == "RUNNING" or (retry and snap["status"] == "QUEUED"):
            self.schedule(p, snap["runId"])

    async def authenticate(self, request):
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise AgentError("UNAUTHORIZED", 401)
        return await self.bridge.principal(auth[7:])

    async def check_meta(self, p, meta):
        if _expired(meta):
            raise AgentError("RUN_NOT_FOUND", 404)
        if access := VideoAccess.from_metadata(meta):
            await access.require(self.bridge, p)

        for vid in {r["videoId"] for r in meta.get("memoryRefs", []) if "videoId" in r}:
            await VideoAccess(vid, readable=True).require(self.bridge, p)
        for grant in meta.get("historyAccess", []):
            await self.check_meta(p, grant)
        if meta.get("videoEvidence"):
            from .video import recheck

            await recheck(self, p, meta["videoEvidence"])

    async def record(self, p, rid):
        row = await self.store.get(p.owner, "runs", str(rid))
        if row is None:
            raise AgentError("RUN_NOT_FOUND", 404)
        row["meta"] = await history.authorized_meta(self, p, row)
        # Older accepted runs predate the task projection. Never rewrite their snapshots.
        if (
            row["snapshot"]["status"] == "SUCCEEDED"
            and "javaHistory" not in row
            and not row["snapshot"].get("task")
            and row["snapshot"].get("executionPolicy", {}).get("semanticsVersion")
            not in ("echovideo-python-v4", "echovideo-python-v7", *PROJECTED)
        ):
            row["snapshot"]["task"] = await task_view(self.store, p, row)
        return row

    async def require_replay(self, p, row):
        """Recheck only protected runs after external authorization or slow ASGI sends.

        The memory endpoint and message search use record() directly to redact
        individual items. Never hand the raw snapshot to a client on that basis.
        """
        if not guarded(row):
            return
        snap = row["snapshot"]
        rid = snap["runId"]
        async with self.store.transaction() as tx:
            await tx.guard_owner(p.owner)
            current = (
                await tx.history_source(p.owner, rid) if tx.normalized else await tx.get(p.owner, "runs", rid)
            )
            if not current or _expired(current["meta"]):
                raise AgentError("RUN_NOT_FOUND", 404)
            if any(
                current["snapshot"].get(k) != snap.get(k) for k in ("sessionId", "runId", "turnSeq", "status")
            ) or any(current.get(k) != row.get(k) for k in ("previous", "tools", "memoryEpochs")):
                raise AgentError("STORAGE_VERSION_CONFLICT", 409)
            # authorized_meta may append video grants for old copies. Check
            # the proof of the actual page, not a replacement read afterwards.
            if await Visibility(tx, p.owner).allowed(row) is None:
                raise AgentError("MEMORY_CONTEXT_CHANGED", 409)
            if current["meta"] != row["meta"]:
                before, after = row["meta"].copy(), current["meta"].copy()
                if (
                    "read_history" in row["tools"]
                    and before.get("historyGrantVersion") != history.GRANT_VERSION
                    and all(
                        grant in before.get("historyAccess", []) for grant in after.get("historyAccess", [])
                    )
                ):
                    before.pop("historyAccess", None)
                    after.pop("historyAccess", None)
                if before != after:
                    raise AgentError("STORAGE_VERSION_CONFLICT", 409)

    async def stream_page(self, p, rid, after):
        if self.store.normalized:
            async with self.store.transaction() as tx:
                row = await tx.stream_page(p.owner, rid, after)
            # The old history-grant fallback still needs the authorized session prefix.
            row["meta"] = await history.authorized_meta(self, p, row)
        else:
            row = await self.record(p, rid)
            row = {**row, "eventTail": len(row["events"]), "events": row["events"][after:]}
        await self.require_replay(p, row)
        expiry = row["meta"].get("javaEventsExpireAt")
        if expiry and datetime.now(UTC) >= datetime.fromisoformat(expiry):
            raise AgentError("EVENTS_EXPIRED", 410)
        if not 0 <= after <= row["eventTail"]:
            raise AgentError("INVALID_CURSOR")
        return row

    async def owned(self, p, run_id):
        row = await self.record(p, run_id)
        snap = row["snapshot"]
        if not snap.get("task") and row["meta"].get("plainChat"):
            snap = {**snap, "task": await task_view(self.store, p, row, display=True)}
        await self.require_replay(p, row)
        return snap

    async def message_page(self, p, sid, before):
        from .message_visibility import redact

        # Retry one local selection if a turn changes or expires while the
        # bridge is authorizing it. A denial still fails the entire page.
        for _ in range(2):
            async with self.store.transaction() as tx:
                if tx.normalized:
                    page = await tx.page(p.owner, sid, before)
                    rows = await tx.get_many(p.owner, "runs", {m["runId"] for m in page})
                else:
                    page, rows = await _document_page(tx, p.owner, sid, before)
            if not page:
                return []
            for m in page:
                row = rows.get(m["runId"])
                if (
                    not row
                    or row["snapshot"]["sessionId"] != sid
                    or row["snapshot"]["runId"] != m["runId"]
                    or m not in row["messages"]
                ):
                    raise AgentError("STORAGE_CORRUPT", 409)
            try:
                for row in rows.values():
                    await history.authorized_meta(self, p, row)
            except AgentError as exc:
                if exc.code == "RUN_NOT_FOUND" and _expired(row["meta"]):
                    continue
                raise
            async with self.store.transaction() as tx:
                if tx.normalized:
                    current = await tx.page_current(p.owner, sid, rows)
                else:
                    current = await _document_page(tx, p.owner, sid, before) == (page, rows)
                if current:
                    page = await redact(tx, p.owner, page, rows)
            if current and not any(_expired(row["meta"]) for row in rows.values()):
                return page
        raise AgentError("STORAGE_VERSION_CONFLICT", 409)

    async def artifact_record(self, p, run_id):
        row = await self.record(p, run_id)
        doc = await self.store.get(p.owner, "artifacts", str(run_id))
        await self.require_replay(p, row)
        if "javaHistory" in row:
            expected = row["javaHistory"].get("artifactHash")
            if expected != (fingerprint(doc) if doc is not None else None):
                raise AgentError("STORAGE_CORRUPT", 409)
        return row["snapshot"], doc or {}

    async def artifact(self, p, run_id, artifact_id):
        snap, doc = await self.artifact_record(p, run_id)
        if snap["status"] == "SUCCEEDED":
            for artifact in doc.get("items", []):
                if str(artifact["id"]) == str(artifact_id):
                    item = await self.vault.read(p.owner, str(run_id), artifact)
                    await self.owned(p, run_id)
                    return item
        raise AgentError("RESULT_NOT_FOUND", 404)

    async def create(self, p, body, key):
        # Resolve only after idempotency lookup. A catalog change must not orphan a retried run.
        row, fresh = await self.ledger.admit(p, body, key, lambda: self.registry.select(body.get("modelId")))
        if fresh and self.settings.process_role != "api" and row["snapshot"]["runId"] not in self.inflight:
            self.schedule(p, row["snapshot"]["runId"])
        elif not fresh:
            await history.authorized_meta(self, p, row)
            await self.require_replay(p, row)
            self.reconnect(p, row, retry=True)
        return row["snapshot"]

    def schedule(self, p, rid, resume=False):
        if rid in self.inflight:
            raise AgentError("INVALID_OPERATION_STATE")
        if self.settings.worker_leases:
            from .worker_runtime import run_claimed

            worker = self.spawn(run_claimed(self, p.owner, rid, p, resume))
        else:
            worker = self.spawn(self.work(p, rid, resume))
        self.inflight[rid] = worker
        worker.add_done_callback(lambda _: self.inflight.pop(rid, None))

    def _renewal_worker(self, p, rid):
        worker = self.inflight.get(rid)
        if worker and not worker.done() and self._renewals.get(worker) == p:
            return worker
        return None

    async def resume(self, p, run_id):
        rid = str(run_id)
        replay = self._renewal_worker(p, rid)
        vid, generation = await feedback.renewal_target(self, p.owner, rid, replay=replay is not None)
        await self.bridge.require(p, vid)
        row = await self.record(p, rid)
        current = self._renewal_worker(p, rid)
        if (
            row["snapshot"]["status"] != "WAITING_OPERATION"
            or row.get("authGeneration", 0) != generation
            or (replay is not None and replay is not current)
        ):
            raise AgentError("INVALID_OPERATION_STATE")
        if current is None:
            if row.get("phase") != "waiting_auth":
                raise AgentError("INVALID_OPERATION_STATE")
            if self.settings.process_role == "api":
                async with self.store.transaction() as tx:
                    current_row = await tx.get(p.owner, "runs", rid)
                    if (
                        not current_row
                        or current_row.get("phase") != "waiting_auth"
                        or current_row["snapshot"]["status"] != "WAITING_OPERATION"
                        or current_row.get("authGeneration") != generation
                    ):
                        raise AgentError("INVALID_OPERATION_STATE")
                    if self.grants:
                        await self.grants.issue(tx, p, "run", rid, current_row["deadline"])
                    current_row["phase"] = "resume_ready"
                    await tx.put(p.owner, "runs", rid, current_row)
                    await tx.put("_", "active", rid, dict(owner=p.owner, deadline=current_row["deadline"]))
                return {"status": "RESUMED", "job_id": rid}
            self.schedule(p, rid, True)
            # Bind the receipt only to this live worker and its credentials, never to disk.
            worker = self.inflight[rid]
            self._renewals[worker] = p
            worker.add_done_callback(self._renewals.pop)
        return {"status": "RESUMED", "job_id": rid}

    async def prepare(self, p, row):
        s = row["snapshot"]
        req = row["request"]
        created = datetime.fromisoformat(s["createdAt"])
        task = Task(
            s["runId"],
            s["sessionId"],
            p,
            req["message"],
            req.get("context", {}),
            created.astimezone(SHANGHAI).date(),
            reply_to=req.get("replyToRunId"),
            requested_at=created,
        )
        if self.settings.adaptive_preparation and preparation.fresh_topic(task):
            return task
        if row["previous"]:
            prev = await self.store.get(p.owner, "runs", row["previous"])
            if prev and (
                prev["snapshot"]["runId"] == row["previous"]
                and prev["snapshot"]["sessionId"] == s["sessionId"]
                and prev["snapshot"]["turnSeq"] + 1 == s["turnSeq"]
            ):
                # Read only this account's ledger metadata. Block e.g. an attempt
                # to bypass confirmation before re-opening the previous media.
                if preparation.guard(task) and not (task.reply_to and prev["meta"].get("taskChoices")):
                    return task
                try:
                    meta = await history.authorized_meta(self, p, prev)
                except AgentError as error:
                    if (
                        error.code not in {"FORBIDDEN", "VIDEO_VERSION_CHANGED"}
                        or task.reply_to
                        or self.settings.adaptive_preparation
                        and adaptive_metric.matches(task)
                        or self.settings.autonomous
                        and preparation.depends_on_previous(task, prev["meta"])
                        or (
                            error.code == "FORBIDDEN"
                            and (
                                self.settings.autonomous
                                or preparation.depends_on_previous(task, prev["meta"])
                            )
                        )
                    ):
                        raise
                else:
                    task.previous = {
                        **meta,
                        "message": prev["request"]["message"],
                        "context": prev["request"].get("context", {}),
                        "evidence": prev["evidence"],
                        **{k: prev["snapshot"][k] for k in ("status", "answer", "runId", "clarification")},
                    }
                    if (answer := task.previous.get("answer")) and answer.get("userOnlyText"):
                        task.previous["answer"] = {**answer, "text": model_text(answer)}
                    if self.settings.autonomous or self.settings.adaptive_preparation:
                        task.previous["sessionId"] = prev["snapshot"]["sessionId"]
        return task

    async def tool_event(self, task, name, phase, call_id=None, *, skill=None):
        return await self.ledger.tool(task.principal.owner, task.run_id, name, phase, call_id, skill=skill)

    async def work(self, p, rid, resume=False):
        async def checkpoint():
            row = await self.store.get(p.owner, "runs", rid)
            if not row or row["snapshot"]["status"] not in ACTIVE:
                raise AgentError("RUN_INACTIVE")

        counter = Usage(
            checkpoint=checkpoint,
            publish=lambda chunk: self.ledger.text(p.owner, rid, chunk),
            audit=lambda meter: self.ledger.audit(p.owner, rid, meter),
        )
        token = usage.set(counter)
        try:
            await self.run_metered(p, rid, counter, resume)
        finally:
            usage.reset(token)

    async def run_metered(self, p, rid, counter, resume):
        pin = None
        try:
            row = await self.store.get(p.owner, "runs", rid)
            if not row or row["snapshot"]["status"] not in ACTIVE:
                return
            pin = self.registry.pinned.set(self.restore(row))
            remain = (datetime.fromisoformat(row["deadline"]) - datetime.now(UTC)).total_seconds()
            if remain <= 0:
                raise AgentError("DEADLINE_EXCEEDED")
            async with asyncio.timeout(remain):
                await self.execute(p, rid, row, counter, resume)
            return
        except AgentError as exc:
            code = exc.code
        except TimeoutError:
            code = "DEADLINE_EXCEEDED"
        except Exception as exc:
            log.error("Run %s failed [%s]", rid, type(exc).__name__)
            code = "INTERNAL_ERROR"
        finally:
            if pin is not None:
                self.registry.pinned.reset(pin)
        if code in {"WAITING_AUTH", "AUTH_CONTEXT_EXPIRED", "UNAUTHORIZED"} and (
            await self.store.get(p.owner, "runs", rid) or {}
        ).get("compound"):
            code = "AUTH_CONTEXT_EXPIRED"
        elif code in {"WAITING_AUTH", "AUTH_CONTEXT_EXPIRED", "UNAUTHORIZED"} and await feedback.pause(
            self, p.owner, rid
        ):
            if await self.ledger.transition(
                p.owner, rid, "WAITING_OPERATION", "WAITING_OPERATION", "waiting_auth"
            ):
                return
            code = "AUTH_CONTEXT_EXPIRED"
        if code != "RUN_NOT_FOUND" or await self.store.get(p.owner, "runs", rid):
            await self.ledger.stop(p.owner, rid, code=code)

    async def execute(self, p, rid, row, counter, resume):
        async with self.slots:
            if resume:
                ctx = await self._resume_context(p, rid, row)
                out = None
            else:
                prepared = await self._foreground(p, rid, row)
                if prepared is None:
                    return
                ctx, out = prepared
        if out is None:
            async with self.leases.hold(p.owner, "feedback", rid) as claim:
                if not claim:
                    return
                out = await self._waiting(ctx, counter, resume=resume)
                if out is not None:
                    await self._deliver(p, rid, out, counter)
                return
        await self._deliver(p, rid, out, counter)

    async def _foreground(self, p, rid, row):
        """Admit or restore a foreground run. Only the ledger can transfer it to a job."""
        restoring = row["snapshot"]["status"] == "RUNNING"
        if not restoring:
            row = await self.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
            if not row:
                return None
        task = await self.prepare(p, row)
        ctx = workflow.Context(self, task)
        state = await self.saver.invoke(self.foreground, ctx, restoring=restoring)
        if state["action"] != "await":
            return ctx, state["outcome"]
        initial = ctx.native.feedback.job if ctx.native and ctx.native.feedback else None
        waiting = await self.ledger.transition(
            p.owner,
            rid,
            "RUNNING",
            "WAITING_OPERATION",
            initial_job=initial,
            resolved=ctx.task if ctx.task != task and not initial else None,
        )
        return (ctx, None) if waiting else None

    async def _resume_context(self, p, rid, row):
        task = await self.prepare(p, row)
        if "waitingScope" in row or "waitingScopeHash" in row:
            scope = row.get("waitingScope")
            if row.get("waitingScopeHash") != scope_fingerprint(p.owner, rid, row, scope):
                raise AgentError("INVALID_OPERATION_STATE")
            scope = dict(scope)
            task.published_at = scope.pop("published_at", None)
            task = task.with_read_scope(scope)
        elif task.reply_to and task.previous.get("taskChoices") and not row.get("feedbackHash"):
            raise AgentError("OPERATION_RESULT_UNKNOWN")
        return workflow.Context(self, task)

    async def _waiting(self, ctx, counter, *, resume):
        """An operation holds no foreground slot. Each handoff fences cancellation."""
        p, rid = ctx.task.principal, ctx.task.run_id
        async with self.operations:
            if not await self.ledger.transition(
                p.owner, rid, "WAITING_OPERATION", "WAITING_OPERATION", "processing"
            ):
                return None
            result = await feedback.resume_delivery(self, p, rid, counter) if resume else None
            if result is None:
                result = await workflow.operation(ctx)
        async with self.slots:
            if not await self.ledger.transition(
                p.owner, rid, "WAITING_OPERATION", "WAITING_OPERATION", "resuming"
            ):
                return None
            state = await self.graph.ainvoke({"outcome": result}, context=ctx)
            if ctx.sequence:
                return await ctx.sequence.advance(ctx, state["outcome"])
            return state["outcome"]

    async def _deliver(self, p, rid, out, counter):
        await self.check_meta(p, out.meta)
        if out.artifacts and self.vault.backend:
            # Keep the original report for comparison with the acknowledged result.
            staged = await self.vault.stage(p.owner, rid, [dict(item) for item in out.artifacts])
            verify_staged(out.artifacts, staged)
            await self.check_meta(p, out.meta)
            return await self.ledger.deliver(p, rid, out, counter.calls, counter.tokens, staged)
        await self.ledger.deliver(p, rid, out, counter.calls, counter.tokens)
