"""One recoverable LangGraph superstep per active foreground run.

There is one node per step. Only a deterministic read or the pure final
validator can be next. Planner transcripts and partially executed batches
are deliberately outside this protocol. Use the ledger's single writer.
"""

from dataclasses import asdict

from langgraph.checkpoint.base import BaseCheckpointSaver, CheckpointTuple

from .contracts import AgentError, Outcome
from .ledger import fingerprint, load
from .model import usage
from .task_view import JOINT_VERSION, PLANNERS

NAMESPACE = "graph_checkpoints"
READ = "branch:to:domain"
DECIDE = "branch:to:decide"
FORMAT = "foreground-v1"


def graph_config(owner, rid, *, resume=False, checkpoint_id=None):
    keys = dict(owner=owner, thread_id=rid, checkpoint_ns="", resume_saved=resume)
    if checkpoint_id:
        keys["checkpoint_id"] = checkpoint_id
    return {"configurable": keys}


def binding(owner, row, doc):
    snap = row["snapshot"]
    return fingerprint(
        [
            owner,
            snap["runId"],
            snap["sessionId"],
            snap["createdAt"],
            snap["executionPolicy"],
            row["request"],
            row["previous"],
            row["deadline"],
            row.get("choice"),
            row.get("liveMeter"),
            row.get("streamOpen"),
            row.get("toolSpans"),
            *([row.get("planning")] if snap["executionPolicy"].get("semanticsVersion") in PLANNERS else []),
            doc,
        ]
    )


def _sealed_fallback(row):
    """A metered fallback may resume its frozen deterministic read, never the paid planner."""
    live = row.get("liveMeter") or {}
    calls = live.get("observations", [])
    version = row["snapshot"]["executionPolicy"].get("semanticsVersion")
    decisions = [call.get("proposal") for call in calls]
    return (
        version in PLANNERS
        and row.get("planning", {}).get("mode") == "host_fallback"
        and row["snapshot"]["preparationCalls"] == live.get("calls") == len(calls)
        and (decisions == ["READY"] or version == JOINT_VERSION and decisions == ["INCOMPLETE", "READY"])
        and all("end" in call for call in calls)
        and (version != JOINT_VERSION or all(call.get("dispatched") is True for call in calls))
    )


def project(checkpoint):
    """Keep only the channels consumed by the sole remaining node."""
    values = checkpoint["channel_values"]
    if READ in values and values.get("branch") in {"query", "history"}:
        return {READ: None, "branch": values["branch"], "read_scope": values["read_scope"]}
    if DECIDE in values and (out := values.get("outcome")) is not None:
        return {DECIDE: None, "outcome": asdict(out), "refs": values.get("refs", [])}
    return None


def decode(doc):
    cp = doc["checkpoint"]
    values = cp["channel_values"]
    if doc["format"] != FORMAT or cp["v"] != 4:
        raise AgentError("INVALID_CHECKPOINT")
    if set(values) == {READ, "branch", "read_scope"} and values["branch"] in {"query", "history"}:
        if set(values["read_scope"]) != {"message", "context", "reply_to"}:
            raise AgentError("INVALID_CHECKPOINT")
    elif set(values) == {DECIDE, "outcome", "refs"}:
        values["outcome"] = Outcome(**values["outcome"])
    else:
        raise AgentError("INVALID_CHECKPOINT")
    return cp


async def verify_decision(tx, owner, rid, row, out):
    """A foreground commit must match the same decision that a restart would replay."""
    doc = await tx.get(owner, NAMESPACE, rid)
    if not doc or row.get("graphHash") != binding(owner, row, doc):
        raise AgentError("INVALID_CHECKPOINT")
    values = decode(doc)["channel_values"]
    if DECIDE not in values:
        raise AgentError("INVALID_CHECKPOINT")
    expected = values["outcome"]
    if values["refs"]:
        expected.meta["memoryRefs"] = values["refs"]
    if fingerprint(asdict(out)) != fingerprint(asdict(expected)):
        raise AgentError("INVALID_EVIDENCE")


class ForegroundSaver(BaseCheckpointSaver):
    """Async, latest-only. No time travel, forks, interrupts or parallel tasks."""

    def __init__(self, store):
        super().__init__()
        self.store = store

    async def invoke(self, graph, ctx, *, restoring):
        """The foreground graph alone may resume a durable LangGraph step."""
        task = ctx.task
        return await graph.ainvoke(
            None if restoring else {},
            config=graph_config(task.principal.owner, task.run_id, resume=restoring),
            context=ctx,
            durability="sync",
        )

    async def latest(self, owner, rid):
        async with self.store.transaction() as tx:
            row = await load(tx, owner, rid)
            if row["snapshot"]["status"] != "RUNNING":
                raise AgentError("RUN_INACTIVE")
            doc = await tx.get(owner, NAMESPACE, rid)
        try:
            if not doc or row.get("graphHash") != binding(owner, row, doc):
                raise AgentError("INVALID_CHECKPOINT")
            cp = decode(doc)
            return row, cp, doc["step"], doc["stream"]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise AgentError("INVALID_CHECKPOINT") from None

    async def aget_tuple(self, config):
        keys = config["configurable"]
        if not keys.get("resume_saved"):
            return None
        owner, rid = keys["owner"], keys["thread_id"]
        row, cp, step, stream = await self.latest(owner, rid)
        if keys.get("checkpoint_id") not in (None, cp["id"]):
            raise AgentError("INVALID_CHECKPOINT")
        meter = usage.get()
        if meter is not None:
            if live := row.get("liveMeter"):
                meter.calls, meter.tokens = live["calls"], live["tokens"]
                meter.observations = live["observations"]
            if stream:
                meter.final_stream = cp["channel_values"]["outcome"].text
        return CheckpointTuple(
            config=graph_config(owner, rid, resume=True, checkpoint_id=cp["id"]),
            checkpoint=cp,
            metadata={"source": "loop", "step": step, "parents": {}},
            pending_writes=[],
        )

    async def aput(self, config, checkpoint, metadata, new_versions):
        keys = config["configurable"]
        owner, rid = keys["owner"], keys["thread_id"]
        if (values := project(checkpoint)) is not None:
            cp = {
                k: checkpoint[k]
                for k in ("v", "id", "ts", "channel_versions", "versions_seen", "updated_channels")
            }
            if cp["v"] != 4:
                raise AgentError("INVALID_CHECKPOINT")
            cp["channel_values"] = values
            meter = usage.get()
            stream = bool(
                meter and meter.final_stream and meter.final_stream == values.get("outcome", {}).get("text")
            )
            doc = dict(format=FORMAT, checkpoint=cp, step=metadata["step"], stream=stream)
            async with self.store.transaction() as tx:
                row = await load(tx, owner, rid)
                if row["snapshot"]["status"] != "RUNNING":
                    raise AgentError("RUN_INACTIVE")
                if READ in values and (
                    row.get("toolSpans") or (row.get("liveMeter") and not _sealed_fallback(row))
                ):
                    raise AgentError("INVALID_CHECKPOINT")
                row["graphHash"] = binding(owner, row, doc)
                await tx.put(owner, NAMESPACE, rid, doc)
                await tx.put(owner, "runs", rid, row)
        return graph_config(owner, rid, checkpoint_id=checkpoint["id"])

    async def aput_writes(self, config, writes, task_id, task_path=""):
        # Partial writes are never a restart point. In particular, a tool's
        # uncommitted response must not become the next model's input.
        return None
