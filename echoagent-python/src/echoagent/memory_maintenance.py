"""Opt-in cross-session review scheduling. No model requests or automatic edits."""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

from .contracts import AgentError
from .ledger import fingerprint
from .storage_due import micros

QUEUE = "memory_review_pending"
STATE = "memory_maintenance"
MIN_CHANGES = 5
INTERVAL = timedelta(hours=24)


async def _now(tx):
    if tx.pooled:
        return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=await tx.now_us())
    return datetime.now(UTC)


def _epochs(conf):
    return [conf["consentEpoch"], conf["eraseEpoch"]]


async def clear(tx, owner):
    # The owner record and queue marker are written and removed together.
    if await tx.get(owner, STATE, "review"):
        await tx.delete(owner, STATE, "review")
        await tx.delete("_", QUEUE, fingerprint(owner))


async def schedule(tx, owner, conf):
    """Follow MemoryDream's account sequence. Only USER bodies enter the comparison."""
    if conf["mode"] != "ON" or not conf["autoExtract"]:
        return
    state = await tx.get(owner, STATE, "review") or {"through": 0}
    if conf["sequence"] - state["through"] < MIN_CHANGES:
        return
    now = await _now(tx)
    after = datetime.fromisoformat(state["completed"]) + INTERVAL if "completed" in state else now
    marker = dict(owner=owner, epochs=_epochs(conf), after=after.isoformat(), sequence=conf["sequence"])
    await tx.put(owner, STATE, "review", {**state, "pending": fingerprint(marker)})
    await tx.put("_", QUEUE, fingerprint(owner), marker)


async def _consume(tx, key, marker):
    from .memory import settings
    from .memory_consolidation import _active

    owner = marker["owner"]
    await tx.guard_owner(owner)
    state = await tx.get(owner, STATE, "review")
    if not state or state.get("pending") != fingerprint(marker):
        return False
    now = await _now(tx)
    if datetime.fromisoformat(marker["after"]) > now:
        return False
    conf = await settings(tx, owner)
    ready = (
        conf["mode"] == "ON"
        and conf["autoExtract"]
        and _epochs(conf) == marker["epochs"]
        and conf["sequence"] == marker["sequence"]
        and conf["sequence"] - state["through"] >= MIN_CHANGES
        and ("completed" not in state or datetime.fromisoformat(state["completed"]) + INTERVAL <= now)
    )
    if ready:
        await _active(tx, owner, generate=True)
        state = {"through": conf["sequence"], "completed": (await _now(tx)).isoformat()}
    else:
        del state["pending"]
    # Owner lock first. Acquire the shared index lock only after comparing
    # candidates, never for the duration of the cross-page traversal.
    if await tx.get("_", QUEUE, key) != marker:
        raise AgentError("STORAGE_FENCED", 409)
    await tx.put(owner, STATE, "review", state)
    await tx.delete("_", QUEUE, key)
    if not ready and _epochs(conf) == marker["epochs"] and conf["sequence"] > marker["sequence"]:
        # A writer with background maintenance disabled may have advanced
        # this account. Never run the stale job or strand its replacement.
        await schedule(tx, owner, conf)
    return ready


async def maintain(store, leases=None):
    pending = await store.due("_", QUEUE, limit=8, rotate=True)
    if not store.normalized:
        now = micros(datetime.now(UTC))
        pending = {k: v for k, v in pending.items() if micros(v["after"]) <= now}
    completed, failure = 0, None
    for key, marker in list(pending.items())[:8]:
        try:
            owner = marker["owner"]
            if key != fingerprint(owner):
                continue
            async with (
                leases.hold(owner, "memory", "review", heartbeat=False) if leases else nullcontext(True)
            ) as claim:
                if claim:
                    async with store.transaction() as tx:
                        completed += int(await _consume(tx, key, marker))
        except Exception as exc:
            # Each failed transaction retains its own pending marker. Other
            # owners should progress before the worker reports this error.
            failure = failure or exc
    if failure is not None:
        raise failure
    return completed
