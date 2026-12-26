"""Feedback calls share a single verified waiting job; the model never owns its key."""

from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

from .contracts import AgentError
from .feedback import followup
from .feedback import workflow as audience
from .feedback.materials import Materials
from .feedback.recovery import recoverable, uncertain
from .feedback.stores import JOBS, persist
from .model import usage
from .tool_guard import ensure

SOURCES = {"analyze_comments": "COMMENT", "analyze_danmaku": "DANMAKU"}


class FeedbackRun:
    def __init__(self, svc, task, conditions, *, guided=False):
        self.guided = guided
        self.svc, self.task, self.scope = svc, task, conditions
        self.job = audience.new_job(svc, task, deepcopy(conditions["request"]))
        self.job.update(workflow="native-feedback-v1", instruction=task.message, planning_usage=[0, 0])
        self.sources = {}
        self.materials = None
        self.analysis = None

    def seal(self, version):
        """Restore only the admitted collection and media scope after a credential renewal."""
        vision = self.scope["vision"]
        self.job.update(
            report_requested=self.scope["report"],
            include_visual=vision,
            require_visual=vision,
        )
        if vision:
            ensure(version)
            self.job.update(
                required_version=version, video_interval=[self.scope["start_ms"], self.scope["end_ms"]]
            )

    async def plan(self, adapter, messages, tools, planning_usage):
        """Charge planner calls separately from text analysis and video. Never replay a planner."""
        meter = usage.get()
        before = (meter.calls, meter.tokens) if meter else (0, 0)
        self.job["pending_plan"] = True
        await persist(self.svc.store, self.task.principal.owner, self.job)
        msg = (
            await adapter.invoke(messages, tools, required=True)
            if self.guided
            else await adapter.invoke(messages, tools)
        )
        if meter:
            self.job["planning_usage"] = [
                planning_usage[0] + meter.calls - before[0],
                planning_usage[1] + meter.tokens - before[1],
            ]
        self.job.pop("pending_plan")
        await persist(self.svc.store, self.task.principal.owner, self.job)
        return msg

    def check(self, name, args, vision):
        report = self.scope["report"]
        requested = self.scope["request"]["sources"]
        if name in SOURCES:
            source = SOURCES[name]
            ensure(source in requested and source not in self.sources)
            if name == "analyze_danmaku":
                ensure(args.get("video_evidence_id") == vision)
        elif name == "prepare_feedback_materials":
            ensure(report and not self.materials)
        elif name == "generate_feedback_report":
            ensure(report and self.materials and args["materials_id"] == self.materials)
        elif name == "create_feedback_report":
            ensure(report)
            if "evidence_id" in args:
                ensure(self.analysis and args == {"evidence_id": self.job["evidence_id"]})
            else:
                expected = {s.lower() + "_evidence_id": self.sources.get(s) for s in requested}
                ensure(all(expected.values()) and args == expected)
        elif name == "analyze_feedback":
            # Arbitrary analysis UUIDs must never create a cross-run lookup capability.
            ensure("analysis_id" not in args and not self.analysis)
        else:
            raise AgentError("TOOL_NOT_AVAILABLE")
        if name in {"analyze_feedback", "generate_feedback_report", "create_feedback_report"}:
            ensure(bool(vision or self.job.get("video_fallback_reason")) == self.scope["vision"])
            if name != "create_feedback_report":
                ensure(args.get("video_evidence_id") == vision)

    async def reserve_video(self):
        ensure(not self.job.get("video_fallback_reason") and not self.job.get("video_reserved"))
        self.video_before = audience.begin_video(self.job)
        await persist(self.svc.store, self.task.principal.owner, self.job)

    async def record_video(self, video, fallback=None):
        if video:
            self.job["video"] = {
                k: video[k]
                for k in (
                    "videoId",
                    "sourceVersion",
                    "startMs",
                    "endMs",
                    "summary",
                    "coverage",
                    "moments",
                    "sampledAtMs",
                )
            }
        else:
            self.job["video_fallback_reason"] = fallback
        audience.finish_video(self.job, self.video_before)
        await persist(self.svc.store, self.task.principal.owner, self.job)

    async def call(self, name):
        if name in SOURCES or name == "prepare_feedback_materials":
            rows, _ = await audience.prepare_snapshot(self.svc, self.task, self.job)
            scope = SOURCES.get(name)
            selected = [r for r in rows if not scope or r.source == scope]
            summary = {"records": len(selected), "eligible": len(Materials(selected).eligible)}
            ref = "fb_" + uuid4().hex
            if scope:
                self.sources[scope] = ref
                if self.scope["report"] or set(self.sources) != set(self.scope["request"]["sources"]):
                    return dict(summary, source=scope, evidence_id=ref)
            else:
                self.materials = ref
                return dict(summary, materials_id=ref)
        if not self.analysis:
            # Stage output only in memory until the matching report tool is admitted.
            self.analysis = await audience._process(self.svc, self.task, self.job, self.task.message)
        if name == "analyze_feedback" and self.scope["report"] and self.analysis.artifacts:
            facts = self.analysis.evidence[0]["feedback"]
            return {"evidence_id": self.job["evidence_id"], "summary": facts["summary"]}
        return self.analysis


async def execute(ctx, start):
    svc, task, native = ctx.svc, ctx.task, ctx.native
    owner = task.principal.owner
    if not native:
        if followup.requested(task):
            return await followup.upgrade(svc, task)
        job = await svc.store.get(owner, JOBS, task.run_id)
        if job:
            from .native_dialog import strip_scope

            if not recoverable(job):
                raise AgentError("OPERATION_RESULT_UNKNOWN")
            # Never repeat discovery on renewal. A newer upload could change the selected ordinal.
            vid = str(job["request"]["videoId"])
            ensure(job["job_id"] == task.run_id and task.context.get("videoId", vid) == vid)
            if "instruction" in job and not job.get("confirmed_from"):
                return await audience._execute_job(
                    svc, task, job["instruction"], vid, literal=job.get("literal")
                )
            # Compatibility with older jobs predating the resolved instruction.
            if task.previous.get("selectionPending") and task.reply_to:
                task = replace(task, message=strip_scope(task.previous["message"]) + " " + task.message)
            elif "《" in task.message and not audience.literal_target(task.message):
                task = replace(task, message=strip_scope(task.message))
            task = replace(task, context={**task.context, "videoId": vid})
        return await audience.execute(svc, task)
    job = native.feedback.job
    if job["phase"] == "WAITING_AUTH":
        # The RUNNING -> WAITING_OPERATION transition saved this job atomically.
        raise AgentError("WAITING_AUTH")
    await persist(svc.store, owner, job)
    try:
        state = await svc.graph.ainvoke(start, context=ctx)
        result = state["outcome"]
        if result.clarification:
            job.update(phase="NEEDS_INPUT")
        else:
            await native.checkpoint()
            job.update(phase="READY", completed_work=2 + len(job.get("steps", {})), error_code="")
        await persist(svc.store, owner, job, result=result)
        return result
    except AgentError as exc:
        job["planning_usage"] = native.planning_usage.copy()
        expired = exc.code in {"UNAUTHORIZED", "AUTH_CONTEXT_EXPIRED", "WAITING_AUTH"}
        if expired and uncertain(job):
            job.update(phase="FAILED", error_code="OPERATION_RESULT_UNKNOWN")
            await persist(svc.store, owner, job)
            raise AgentError("OPERATION_RESULT_UNKNOWN") from exc
        job.update(phase="WAITING_AUTH" if expired else "FAILED", error_code=exc.code)
        await persist(svc.store, owner, job)
        if expired:
            raise AgentError("WAITING_AUTH") from exc
        raise
