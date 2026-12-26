"""LangGraph controls branching. Authorization and final commit live outside the graph."""

from dataclasses import dataclass
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from . import (
    adaptive_metric,
    autonomous,
    catalog,
    chat_digest,
    constraints,
    delivery,
    dialogue,
    guided,
    history,
    interaction,
    joint_recognition,
    memory,
    native_feedback,
    native_plan,
    planning,
    preparation,
    query,
    trace_metrics,
    video,
)
from .catalog import validate as validate
from .contracts import AgentError, Outcome, Task
from .feedback import followup
from .model import MAX_TURNS, usage
from .native import Session
from .native import encode as native_json


@dataclass
class Context:
    svc: object
    task: Task
    native: Session | None = None
    plan: native_plan.Plan | None = None
    sequence: autonomous.compound.Sequence | None = None


class State(TypedDict, total=False):
    branch: str
    read_scope: dict
    outcome: Outcome
    messages: list[dict]
    steps: int
    tools: list[str]
    action: Literal["deliver", "await", "model", "tool", "clarify"]
    proposals: list[dict]
    refs: list[dict]


async def prepare(state: State, runtime: Runtime[Context]):
    svc, t = runtime.context.svc, runtime.context.task
    enabled = svc.settings.autonomous
    if blocked := preparation.guard(t):
        if enabled:
            await svc.ledger.planning(t, "blocked", reason="guard")
        return {"branch": "direct", "outcome": blocked}
    await preparation.check_switch(svc, t)
    if followup.requested(t):
        if enabled:
            await svc.ledger.planning(t, "host_fallback", intent="report", reason="report_followup")
        return {"branch": "feedback"}
    if history.has_report_path(t.message):
        if enabled:
            await svc.ledger.planning(t, "host_fallback", intent="history", reason="report_link")
        if interaction.matches(t.message):
            return {"branch": "direct", "outcome": query.clarify("请分开指定历史回读与草稿任务。")}
        return {"branch": "history", "read_scope": t.read_scope()}
    if enabled and memory.learning.split_metric(t.message):
        await svc.ledger.planning(t, "compound", reason="memory_and_metric")
        return {"branch": "direct", "outcome": query.clarify("请将记忆保存和指标查询分开提出。")}
    if outcome := await memory.direct(svc, t):
        if enabled:
            await svc.ledger.planning(t, "host_fallback", reason="memory")
        return {"branch": "direct", "outcome": outcome}
    if (svc.settings.adaptive_preparation or svc.settings.faq_file) and not t.reply_to:
        if query.faq_match(svc, t.message):
            await svc.ledger.planning(t, "adaptive", intent="faq", reason="exact")
            return {"branch": "direct", "outcome": await query.execute(svc, t)}
        if svc.settings.adaptive_preparation and (outcome := await adaptive_metric.resolve(svc, t)):
            return {"branch": "direct", "outcome": outcome}
    if exact := await dialogue.repeat(svc, t):
        if enabled:
            await svc.ledger.planning(t, "host_fallback", reason="repeat")
        return {"branch": "direct", "outcome": exact}
    resolved = await (autonomous.resolve(svc, t) if enabled else planning.resolve(svc, t))
    if isinstance(resolved, autonomous.compound.Sequence):
        outcome = await resolved.advance(runtime.context)
        if outcome is None:
            return {"branch": "feedback"}
        return {"branch": "direct", "outcome": outcome}
    if isinstance(resolved, Outcome):
        return {"branch": "direct", "outcome": resolved}
    runtime.context.task = t = resolved.task
    target = resolved.target
    plan = resolved.plan or await native_plan.freeze(svc, t, target)
    if not plan:
        if target in {"query", "history"}:
            # Resolution can rewrite a follow-up into a standalone read. Persist
            # only that resolution, never the Task, principal or visible history.
            return {
                "branch": target,
                "read_scope": t.read_scope(),
            }
        return {"branch": target}
    runtime.context.plan = plan
    runtime.context.native = native = Session(svc, t, plan)
    if plan.waiting:
        # The next ledger transition also creates the job. Authorize its scope
        # before persisting it, and still recheck during execution and delivery.
        try:
            await svc.check_meta(t.principal, plan.access)
        except AgentError as exc:
            if exc.code not in {"UNAUTHORIZED", "AUTH_CONTEXT_EXPIRED", "WAITING_AUTH"}:
                raise
            # Preserve the sealed request for renewal, without starting a
            # planner or taking a snapshot under the expired credentials.
            native.feedback.job.update(phase="WAITING_AUTH", error_code=exc.code)
        # The intent pass belongs to this same run. Seal its cost with the
        # native job so that recovery never repeats it or resets the budget.
        if (meter := usage.get()) and meter.calls:
            native.planning_usage = [meter.calls, meter.tokens]
            native.feedback.job["planning_usage"] = native.planning_usage.copy()
        return {"branch": "feedback"}
    context = await dialogue.project(svc, t) if plan.kind == "chat" else None
    if isinstance(context, Outcome):
        return {"branch": "direct", "outcome": context}
    prefs, refs = await memory.for_chat(svc, t) if plan.kind == "chat" else ([], [])
    return native.start(prefs, refs, context)


async def domain(state: State, runtime: Runtime[Context]):
    target = state["branch"]
    if target == "feedback":
        return {"action": "await"}
    handler = {"history": history, "query": query, "interaction": interaction, "video": video}[target]
    ctx = runtime.context
    task = ctx.task.with_read_scope(state["read_scope"]) if target in {"query", "history"} else ctx.task
    return {"outcome": await handler.execute(ctx.svc, task)}


def proposal(ctx: Context, result, tools):
    result.tools = tools
    result.meta = {**ctx.native.meta(), **result.meta}
    constraints.planned(ctx.plan, ctx.task, result, demo=ctx.svc.bridge.base_url is None)
    return {"outcome": result}


async def model(state: State, runtime: Runtime[Context]):
    if state["steps"] >= MAX_TURNS:
        raise AgentError("STEP_LIMIT")
    native = runtime.context.native
    await native.checkpoint()
    refs = state.get("refs")
    digest = native.chat_meta.get("chatDigest")

    async def verify_chat():
        svc = runtime.context.svc
        p = runtime.context.task.principal
        await svc.check_meta(p, {"memoryRefs": refs or []})
        async with svc.store.transaction() as tx:
            if refs:
                await memory.validate_refs(tx, p.owner, refs)
            if digest:
                await chat_digest.validate(tx, p.owner, native.task.session_id, digest)

    if refs or digest:
        await verify_chat()
    meter = usage.get()
    before = (meter.calls, meter.tokens) if meter else (0, 0)
    adapter = runtime.context.svc.model
    tools = state["tools"]
    messages = state["messages"]
    if native.guided and not state["steps"]:
        await native.bootstrap()
        if native.host_skill:
            tools = [*tools, "read_skill"]
    step = guided.next_step(native) if native.guided else None
    if native.guided and not step:
        raise AgentError("INVALID_OPERATION_STATE")
    if step:
        messages = step.prompt(native, messages)
        available = step.schemas(native)
    else:
        available = native.available()
    if runtime.context.svc.settings.joint_recognition and meter:
        messages = joint_recognition.contextualize(meter.observations, messages)
    token = trace_metrics.inputs.set(native.trace_inputs)
    try:
        if native.live:
            msg = await adapter.invoke(messages, None, live=True)
            if msg.get("tool_calls"):
                raise AgentError("TOOL_NOT_AVAILABLE")
        elif native.feedback:
            msg = await native.feedback.plan(adapter, messages, available, native.planning_usage)
        elif step:
            msg = await adapter.invoke(messages, available, required=True)
        elif refs or digest:
            # The durable budget reservation can race a deletion or opt-out.
            msg = await adapter.invoke(messages, available, recheck=verify_chat)
        else:
            msg = await adapter.invoke(messages, available)
    finally:
        trace_metrics.inputs.reset(token)
        # A transport timeout still consumes the reserved call and its budget.
        if meter:
            if step and meter.calls > before[0] and meter.observations:
                meter.observations[-1]["expected_tool"] = step.name
            native.planning_usage[0] += meter.calls - before[0]
            native.planning_usage[1] += meter.tokens - before[1]
            if native.plan.kind != "chat" or native.listings:
                meter.final_stream = None
    await native.checkpoint()
    proposals = msg.get("tool_calls")
    if proposals is None or proposals == []:
        text = msg.get("content")
        if not isinstance(text, str) or not text.strip():
            raise AgentError("INVALID_ANSWER")
        if step:
            # Do not feed unverified prose back to the provider. Retry only
            # before dispatch, on the same frozen stage and within all budgets.
            if meter and meter.observations:
                meter.observations[-1]["validation"] = "MISSING_TOOL_CALL"
            if native.missing_retries or native.corrections >= 2:
                raise AgentError("EVIDENCE_REQUIRED")
            native.missing_retries += 1
            native.corrections += 1
            return {"action": "model", "steps": state["steps"] + 1, "tools": tools}
        return proposal(runtime.context, native.finish(text.strip()), tools)
    return {"action": "tool", "proposals": proposals, "steps": state["steps"] + 1, "tools": tools}


async def tool(state: State, runtime: Runtime[Context]):
    native = runtime.context.native
    tools = state["tools"]
    try:
        batch = native.preflight(state["proposals"])
    except catalog.Rejected as error:
        batch = error.calls
        output = await native.correction(error)
    else:
        tools = tools + [name for _, name, _ in batch]
        output = await native.execute(batch)
    if isinstance(output, Outcome):
        return proposal(runtime.context, output, tools)
    if native.guided and guided.next_step(native) is None:
        # Metric and video conclusions already render strictly from receipts.
        # Never ask for a second, ungrounded answer once evidence is complete.
        return proposal(runtime.context, native.finish(""), tools)
    # Only the admitted call envelope is replayed. Never forward provider-specific fields.
    calls = [
        {"id": cid, "type": "function", "function": {"name": name, "arguments": native_json(args)}}
        for cid, name, args in batch
    ]
    assistant = {"role": "assistant", "tool_calls": calls}
    return {"messages": [*state["messages"], assistant, *output], "tools": tools}


def decide(state: State):
    if state.get("action") == "await":
        return {"action": "await"}
    out = state.get("outcome")
    delivery.validate(out)
    if state.get("refs"):
        out.meta["memoryRefs"] = state["refs"]
    return {"action": "clarify" if out.clarification else "deliver"}


def build(checkpointer=None):
    graph = StateGraph(State, context_schema=Context)
    for node in (prepare, domain, model, tool, decide):
        graph.add_node(node.__name__, node)
    graph.add_conditional_edges(
        START, lambda s: "decide" if s.get("outcome") else "model" if s.get("messages") else "prepare"
    )
    graph.add_conditional_edges(
        "prepare", lambda s: {"model": "model", "direct": "decide"}.get(s["branch"], "domain")
    )
    graph.add_edge("domain", "decide")
    graph.add_conditional_edges("model", lambda s: "decide" if s.get("outcome") else s["action"])
    graph.add_conditional_edges("tool", lambda s: "decide" if s.get("outcome") else "model")
    graph.add_edge("decide", END)
    return graph.compile(checkpointer=checkpointer)


async def operation(ctx):
    """Enter a waiting operation only after Service has reserved capacity."""
    start = ctx.native.start([], []) if ctx.native else None
    return await native_feedback.execute(ctx, start)
