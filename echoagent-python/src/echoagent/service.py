"""Application lifecycle. The database owns terminal state, tasks own capacity."""

import asyncio
import logging
from datetime import UTC, datetime

import httpx

from . import feedback, workflow
from .business import SHANGHAI, Business
from .contracts import AgentError, Task
from .ledger import ACTIVE, Ledger, fingerprint
from .model import Model, Usage, usage
from .store import Store

log = logging.getLogger(__name__)


class Service:
    def __init__(self, settings, transport=None):
        self.settings = settings
        self.store = Store(settings.database)
        self.ledger = Ledger(self.store, settings)
        self.client = httpx.AsyncClient(
            transport=transport, follow_redirects=False, trust_env=False, timeout=15
        )
        self.bridge = Business(settings.bridge_url, self.client)
        self.model = Model(self.client, settings) if settings.model_name else None
        self.allow_publish = settings.allow_publish
        self.graph = workflow.build()
        self.background = set()
        self.slots = asyncio.Semaphore(settings.workers)
        self.operations = asyncio.Semaphore(settings.workers)
        self.streams = asyncio.Semaphore(64)
        self.inflight = {}
        self.watch = None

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
        # A test principal must never acquire live history through a reused database.
        binding = {"site": fingerprint(self.bridge.base_url or "isolated-demo")}
        if not await self.store.replace("_", "schema", "site", None, binding):
            if await self.store.get("_", "schema", "site") != binding:
                raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
        await self.recover()
        self.watch = self.spawn(self.expire())

    async def close(self):
        # Finish outstanding database statements before closing the single connection.
        if self.watch:
            self.watch.cancel()
        pending = list(self.background)
        if pending:
            _, unfinished = await asyncio.wait(pending, timeout=2)
            for worker in unfinished:
                worker.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        await self.client.aclose()
        await self.store.close()

    async def expire(self):
        while True:
            await asyncio.sleep(1)
            for rid, info in (await self.store.scan("_", "active")).items():
                if datetime.fromisoformat(info["deadline"]) <= datetime.now(UTC):
                    try:
                        await self.ledger.stop(info["owner"], rid, code="DEADLINE_EXCEEDED")
                    except AgentError as e:
                        if e.code != "RUN_NOT_FOUND":
                            raise

    async def recover(self):
        demo = {}
        if not self.bridge.base_url:
            for token in ("demo", "demo-alice", "demo-bob", "other"):
                p = await self.bridge.principal(token)
                demo[p.owner] = p
        for rid, info in (await self.store.scan("_", "active")).items():
            owner = info["owner"]
            row = await self.store.get(owner, "runs", rid)
            status = row["snapshot"]["status"]
            if status == "RUNNING":
                await self.ledger.stop(owner, rid, code="RUNNER_LOST")
            elif row["model"] != self.settings.model_name:
                await self.ledger.stop(owner, rid, code="MODEL_REVISION_UNAVAILABLE")
            elif datetime.fromisoformat(row["deadline"]) <= datetime.now(UTC):
                await self.ledger.stop(owner, rid, code="DEADLINE_EXCEEDED")
            elif status == "WAITING_OPERATION":
                # A crash can separate durable job pause and foreground handoff.
                job = await self.store.get(owner, "feedback_jobs", rid)
                op = row["snapshot"].get("operation") or {}
                if job and job.get("job_id") == rid == op.get("id") and job.get("phase") == "WAITING_AUTH":
                    if datetime.fromisoformat(job["deadline"]) <= datetime.now(UTC):
                        await self.ledger.stop(owner, rid, code="DEADLINE_EXCEEDED")
                    elif row.get("phase") != "waiting_auth":
                        await self.ledger.transition(
                            owner, rid, "WAITING_OPERATION", "WAITING_OPERATION", "waiting_auth"
                        )
                    continue
                if self.model or owner not in demo:
                    # No raw business credential is persisted. Never guess a paid call's outcome.
                    await self.ledger.stop(owner, rid, code="OPERATION_RESULT_UNKNOWN")
                else:
                    self.schedule(demo[owner], rid, resume=True)
            elif status == "QUEUED" and owner in demo:
                self.schedule(demo[owner], rid)
            else:
                await self.ledger.stop(owner, rid, code="AUTH_CONTEXT_EXPIRED")

    async def authenticate(self, request):
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise AgentError("UNAUTHORIZED", 401)
        return await self.bridge.principal(auth[7:])

    async def check_meta(self, p, meta):
        if vid := meta.get("videoId"):
            await self.bridge.require(p, str(vid), readable=bool(meta.get("readable")))

        for grant in meta.get("historyAccess", []):
            await self.check_meta(p, grant)
        if meta.get("videoEvidence"):
            from .video import recheck

            await recheck(self, p, meta["videoEvidence"])

    async def record(self, p, rid):
        row = await self.store.get(p.owner, "runs", str(rid))
        if row is None:
            raise AgentError("RUN_NOT_FOUND", 404)
        await self.check_meta(p, row["meta"])
        return row

    async def owned(self, p, run_id):
        return (await self.record(p, run_id))["snapshot"]

    async def artifact(self, p, run_id, artifact_id):
        snap = await self.owned(p, run_id)
        if snap["status"] == "SUCCEEDED":
            doc = await self.store.get(p.owner, "artifacts", str(run_id))
            for artifact in (doc or {}).get("items", []):
                if str(artifact["id"]) == str(artifact_id):
                    return artifact
        raise AgentError("RESULT_NOT_FOUND", 404)

    async def create(self, p, body, key):
        if body.get("modelId") and body["modelId"] != self.settings.model_name:
            raise AgentError("MODEL_NOT_AVAILABLE")
        row, fresh = await self.ledger.admit(p, body, key)
        if fresh:
            self.schedule(p, row["snapshot"]["runId"])
        else:
            await self.check_meta(p, row["meta"])
        return row["snapshot"]

    def schedule(self, p, rid, resume=False):
        if rid in self.inflight:
            raise AgentError("INVALID_OPERATION_STATE")
        worker = self.spawn(self.work(p, rid, resume))
        self.inflight[rid] = worker
        worker.add_done_callback(lambda _: self.inflight.pop(rid, None))

    async def resume(self, p, run_id):
        rid = str(run_id)
        row = await self.record(p, rid)
        if row["snapshot"]["status"] != "WAITING_OPERATION" or row.get("phase") != "waiting_auth":
            raise AgentError("INVALID_OPERATION_STATE")
        self.schedule(p, rid, True)
        return {"status": "RESUMED", "job_id": rid}

    async def prepare(self, p, row):
        s = row["snapshot"]
        req = row["request"]
        previous = {}
        if row["previous"]:
            prev = await self.store.get(p.owner, "runs", row["previous"])
            if prev:
                try:
                    await self.check_meta(p, prev["meta"])
                except AgentError as error:
                    if error.code not in {"FORBIDDEN", "VIDEO_VERSION_CHANGED"} or req.get("replyToRunId"):
                        raise
                else:
                    previous = {
                        **prev["meta"],
                        "message": prev["request"]["message"],
                        "context": prev["request"].get("context", {}),
                        "evidence": prev["evidence"],
                        **{k: prev["snapshot"][k] for k in ("status", "answer", "runId", "clarification")},
                    }
        created = datetime.fromisoformat(s["createdAt"])
        return Task(
            s["runId"],
            s["sessionId"],
            p,
            req["message"],
            req.get("context", {}),
            created.astimezone(SHANGHAI).date(),
            previous,
            req.get("replyToRunId"),
            created,
        )

    async def work(self, p, rid, resume=False):
        counter = Usage()
        token = usage.set(counter)
        try:
            row = await self.store.get(p.owner, "runs", rid)
            if not row or row["snapshot"]["status"] not in ACTIVE:
                return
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
            usage.reset(token)
        if code == "WAITING_AUTH":
            if await self.ledger.transition(
                p.owner, rid, "WAITING_OPERATION", "WAITING_OPERATION", "waiting_auth"
            ):
                return
            code = "AUTH_CONTEXT_EXPIRED"
        if code != "RUN_NOT_FOUND" or await self.store.get(p.owner, "runs", rid):
            await self.ledger.stop(p.owner, rid, code=code)

    async def execute(self, p, rid, row, counter, resume):
        async with self.slots:
            if not resume:
                row = await self.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
                if not row:
                    return
            task = await self.prepare(p, row)
            ctx = workflow.Context(self, task)
            if not resume:
                state = await self.graph.ainvoke({}, context=ctx)
                if state["action"] == "await":
                    if not await self.ledger.transition(p.owner, rid, "RUNNING", "WAITING_OPERATION"):
                        return
        if resume or state["action"] == "await":
            # Waiting jobs don't consume foreground slots. A lost response cannot
            # overwrite cancellation or a later session generation.
            async with self.operations:
                if not await self.ledger.transition(
                    p.owner, rid, "WAITING_OPERATION", "WAITING_OPERATION", "processing"
                ):
                    return
                result = await feedback.execute(self, task)
            async with self.slots:
                if not await self.ledger.transition(p.owner, rid, "WAITING_OPERATION", "RUNNING", "resuming"):
                    return
                state = await self.graph.ainvoke({"outcome": result}, context=ctx)
        out = state["outcome"]
        await self.check_meta(p, out.meta)
        await self.ledger.deliver(p, rid, out, counter.calls, counter.tokens)
