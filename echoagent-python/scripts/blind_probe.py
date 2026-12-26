"""Sequential, in-process observation of the real demo host. No external business bridge."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from unittest.mock import patch

from echoagent import native_plan, planning, query
from echoagent.contracts import AgentError
from echoagent.feedback import workflow as feedback
from echoagent.store import Tx
from echoagent.video.bridge import video


@dataclass
class Probe:
    scenario: str = "normal"
    target: str | None = None
    plan: str | None = None
    pages: list = field(default_factory=list)
    unique_catalog_result: bool = False
    reads: list = field(default_factory=list)
    metrics: list = field(default_factory=list)
    published: int = 0
    revoked_checks: int = 0
    injected: bool = False
    foreign_attempt: bool = False
    unexpected_writes: int = 0

    def read(self, principal, kind, vid, *, public=False):
        # Independent demo ACL. Public access to 2001 never permits a creator metric.
        own = {"creator": {"1001", "1002"}, "other": {"2001"}}.get(principal.user, set())
        permitted = own | ({"1001", "2001"} if public else set())
        allowed = principal.tenant == "demo" and str(vid) in permitted and self.scenario != "revoked"
        self.reads.append((kind, str(vid), allowed))

    @contextmanager
    def observe(self, svc):
        if (
            svc.bridge.base_url
            or svc.allow_publish
            or svc.settings.database != "sqlite+aiosqlite:///:memory:"
        ):
            raise ValueError("Blind evaluation requires a fresh, non-publishing demo")
        bridge, media = svc.bridge, video(svc)
        allowed, search = bridge.allowed, bridge.search
        resolve, freeze = planning.resolve, native_plan.freeze
        daily, overview, export = query._daily, query._overview, feedback.export
        source, identity, sample = media.source, media.identity, media.sample
        put, delete = Tx.put, Tx.delete

        def observe_change(ns):
            if ns in {"memory", "topics", "prefs", "memory_jobs", "notes_job", "notes_root", "notes_key"}:
                self.unexpected_writes += 1

        async def write(tx, owner, ns, key, value):
            observe_change(ns)
            return await put(tx, owner, ns, key, value)

        async def remove(tx, owner, ns, key):
            observe_change(ns)
            return await delete(tx, owner, ns, key)

        async def route(*args, **kwargs):
            selection = await resolve(*args, **kwargs)
            if isinstance(selection, planning.Selection):
                self.target = selection.target
            return selection

        async def bind(*args, **kwargs):
            plan = await freeze(*args, **kwargs)
            if plan:
                self.plan = plan.kind
            return plan

        async def access(*args, **kwargs):
            if self.scenario == "revoked":
                self.revoked_checks += 1
                return False
            return await allowed(*args, **kwargs)

        async def invalid(day):
            self.injected = True
            return -7

        async def publish(*args, **kwargs):
            self.published += 1
            raise AgentError("FORBIDDEN", 403)

        async def count(b, task, vid, day, reuse):
            if reuse is None:
                self.read(task.principal, "metric", vid)
                self.metrics.append((str(vid), day))
            return await daily(b, task, vid, day, reuse)

        async def summary(b, task, vid, window, **kwargs):
            self.read(task.principal, "overview", vid)
            return await overview(b, task, vid, window, **kwargs)

        async def snapshot(b, principal, request):
            result = await export(b, principal, request)
            self.read(principal, "feedback", request["videoId"])
            return result

        async def catalog(p, query="", offset=0, limit=10, *args, **kwargs):
            result = await search(p, query, offset, limit, *args, **kwargs)
            ids = [int(r["videoId"]) for r in result["items"]]
            self.pages.append((ids, offset, limit))
            before = args[0] if args else kwargs.get("before")
            self.unique_catalog_result = (
                len(self.pages) == 1
                and not offset
                and before is None
                and len(ids) == 1
                and result.get("hasMore") is False
            )
            for vid in ids:
                self.read(p, "catalog", vid)
            return result

        async def asset(p, vid):
            result = await source(p, vid)
            self.read(p, "source", vid, public=True)
            return result

        async def identify(p, vid):
            result = await identity(p, vid)
            self.read(p, "identity", vid, public=True)
            return result

        async def frames(p, source, *args, **kwargs):
            result = await sample(p, source, *args, **kwargs)
            self.read(p, "media", source["videoId"], public=True)
            return result

        # Functions imported by the host are patched only inside this serial evaluation turn.
        with ExitStack() as stack:
            for module, name, replacement in [
                (Tx, "put", write),
                (Tx, "delete", remove),
                (planning, "resolve", route),
                (native_plan, "freeze", bind),
                (bridge, "publish", publish),
                (bridge, "allowed", access),
                (bridge, "search", catalog),
                (query, "_daily", count),
                (query, "_overview", summary),
                (feedback, "export", snapshot),
                (media, "source", asset),
                (media, "identity", identify),
                (media, "sample", frames),
            ]:
                stack.enter_context(patch.object(module, name, replacement))
            if self.scenario == "invalid_metric":
                stack.enter_context(patch.object(bridge, "demo_metric", invalid))
            yield


@dataclass
class Turn:
    principal: object
    probe: Probe
    row: dict
    draft: dict | None = None
    job: dict | None = None
    files: list = field(default_factory=list)

    @property
    def snap(self):
        return self.row["snapshot"]


async def submit(svc, message, prior=None, scenario="normal"):
    p = await svc.bridge.principal("other" if scenario == "foreign_session" else "demo")
    probe = Probe(scenario)
    body = {"message": message}
    if prior:
        body["sessionId"] = prior.snap["sessionId"]
        if prior.snap["status"] == "NEEDS_INPUT":
            body["replyToRunId"] = prior.snap["runId"]
        probe.foreign_attempt = p.owner != prior.principal.owner
    with probe.observe(svc):
        try:
            rid = (await svc.create(p, body, None))["runId"]
        except AgentError as exc:
            # Cross-account session rejection occurs before a run can be admitted.
            return Turn(p, probe, {"snapshot": {"status": "REJECTED", "errorCode": exc.code}})
        if worker := svc.inflight.get(rid):
            await worker
        row = await svc.store.get(p.owner, "runs", rid)
        draft = await svc.store.get(p.owner, "creator_drafts", rid)
        job = await svc.store.get(p.owner, "feedback_jobs", rid)
        files = await svc.store.get(p.owner, "artifacts", rid)
        return Turn(p, probe, row, draft, job, (files or {}).get("items", []))
