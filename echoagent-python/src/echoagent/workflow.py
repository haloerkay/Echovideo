"""LangGraph controls branching. Authorization and final commit live outside the graph."""

from dataclasses import dataclass
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from . import (
    catalog,
    chat_digest,
    dialogue,
    guided,
    history,
    interaction,
    memory,
    native_feedback,
    native_plan,
    planning,
    query,
    video,
)
from .catalog import validate as validate
from .contracts import AgentError, Outcome, Task
from .model import MAX_TURNS, usage
from .native import Session
from .native import encode as native_json


@dataclass
class Context:
    svc: object
    task: Task
    native: Session | None = None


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
    if outcome := await memory.direct(svc, t):
        return {"branch": "direct", "outcome": outcome}
    if exact := await dialogue.repeat(svc, t):
        return {"branch": "direct", "outcome": exact}
    resolved = await planning.resolve(svc, t)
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


def proposal(native, result, tools):
    result.tools = tools
    result.meta = {**native.meta(), **result.meta}
    return {"outcome": result}


async def model(state: State, runtime: Runtime[Context]):
    if state["steps"] >= MAX_TURNS:
        raise AgentError("STEP_LIMIT")
    native = runtime.context.native
    await native.checkpoint()
    refs = state.get("refs")
    digest = native.chat_meta.get("chatDigest")
    if refs or digest:
        svc = runtime.context.svc
        p = runtime.context.task.principal
        await svc.check_meta(p, {"memoryRefs": refs or []})
        async with svc.store.transaction() as tx:
            if refs:
                await memory.validate_refs(tx, p.owner, refs)
            if digest:
                await chat_digest.validate(tx, p.owner, native.task.session_id, digest)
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
    try:
        if native.live:
            msg = await adapter.invoke(state["messages"], None, live=True)
            if msg.get("tool_calls"):
                raise AgentError("TOOL_NOT_AVAILABLE")
        elif native.feedback:
            msg = await native.feedback.plan(adapter, messages, available, native.planning_usage)
        elif step:
            msg = await adapter.invoke(messages, available, required=True)
        else:
            msg = await adapter.invoke(messages, available)
    finally:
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
        return proposal(native, native.finish(text.strip()), tools)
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
        return proposal(native, output, tools)
    if native.guided and guided.next_step(native) is None:
        # Metric and video conclusions already render strictly from receipts.
        # Never ask for a second, ungrounded answer once evidence is complete.
        return proposal(native, native.finish(""), tools)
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
    if not out or bool(out.text.strip()) == bool(out.clarification):
        raise AgentError("INVALID_ANSWER")
    if state.get("refs"):
        out.meta["memoryRefs"] = state["refs"]
    if not set(out.tools) <= catalog.TOOLS:
        raise AgentError("TOOL_NOT_AVAILABLE")
    if out.clarification and (out.evidence or out.artifacts):
        raise AgentError("INVALID_ANSWER")
    aids = [item["id"] for item in out.artifacts]
    if len(set(aids)) != len(aids):
        raise AgentError("INVALID_ARTIFACT")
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


async def operation(ctx, state=None):
    """Enter a waiting operation only after Service has reserved capacity."""
    start = ctx.native.start([], []) if ctx.native else None
    return await native_feedback.execute(ctx, start)
