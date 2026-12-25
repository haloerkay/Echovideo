"""One bounded, extractive prefix per session. Originals remain authoritative."""

import re

from . import chat_window as window
from .contracts import AgentError
from .ledger import fingerprint

NAMESPACE = "chat_digest"
VERSION = "session-excerpts-v1"
SCAN_PAIRS = 64
SOURCE_BYTES = 98304
BLOCK = 4
PREFIX_BYTES = 1200
_CORRECTION = re.compile(r"更正|改成|改为|纠正|说错|其实|重新设定")


def policy():
    return dict(version=VERSION, scanPairs=SCAN_PAIRS, sourceBytes=SOURCE_BYTES, block=BLOCK)


async def clear(tx, owner):
    for sid in await tx.scan(owner, NAMESPACE):
        await tx.delete(owner, NAMESPACE, sid)


async def authorized(tx, owner, epochs):
    from .memory import settings

    conf = await settings(tx, owner)
    return conf["mode"] == "ON" and epochs == [conf["consentEpoch"], conf["eraseEpoch"]]


def chain_hash(turns):
    return fingerprint([(t.run_id, t.sequence, t.pair(), t.clarification, t.digest_epochs) for t in turns])


async def validate(tx, owner, sid, guard):
    if not await authorized(tx, owner, guard["epochs"]):
        raise AgentError("MEMORY_CONTEXT_CHANGED", 409)
    if guard.get("id"):
        saved = await tx.get(owner, NAMESPACE, sid)
        if not saved or saved.get("version") != VERSION or fingerprint(saved) != guard["id"]:
            raise AgentError("MEMORY_CONTEXT_CHANGED", 409)
        if "chain" in guard:
            from .dialogue import verified_chain

            turns = await verified_chain(tx, owner, sid, guard["epochs"], guard.get("pairs"))
            if not turns or chain_hash(turns) != guard["chain"]:
                raise AgentError("MEMORY_CONTEXT_CHANGED", 409)


def _sample(turns):
    """Keep opening and closing turns, recent corrections and evenly spaced landmarks."""
    if len(turns) <= 8:
        return turns
    indices = {0, len(turns) - 1}
    corrections = [i for i, t in enumerate(turns) if _CORRECTION.search(t.user)]
    indices.update(corrections[-3:])
    for divisor in (2, 4, 8):
        for i in range(1, divisor, 2):
            if len(indices) == 8:
                break
            indices.add(round((len(turns) - 1) * i / divisor))
    return [turns[i] for i in sorted(indices)]


def _lines(turns, width):
    return [[t.sequence, window._excerpt(t.user, width), window._excerpt(t.assistant, width)] for t in turns]


async def _prefix(tx, owner, sid, epochs, turns):
    # Never trust a stored excerpt as a fact or bypass source checks on a cache hit.
    source = fingerprint([VERSION, owner, sid, epochs, [(t.run_id, t.sequence, t.pair()) for t in turns]])
    old = await tx.get(owner, NAMESPACE, sid)
    if (
        old
        and old.get("source") == source
        and old.get("version") == VERSION
        and old.get("checksum") == fingerprint([source, old.get("lines")])
    ):
        return old, True
    sample = _sample(turns)
    for width in (96, 64, 36, 24, 16, 10, 6):
        lines = _lines(sample, width)
        if window.size(lines) <= PREFIX_BYTES:
            doc = dict(version=VERSION, source=source, lines=lines, checksum=fingerprint([source, lines]))
            return doc, False


async def project(tx, owner, sid, epochs, turns):
    """Anchor the stable prefix at a block boundary. Leave the changing tail out of storage."""
    if len(turns) < window.TRIGGER_PAIRS:
        return None
    count = (len(turns) - window.MAX_PAIRS) // BLOCK * BLOCK
    saved, hit = await _prefix(tx, owner, sid, epochs, turns[:count])
    for keep in range(window.MAX_PAIRS, 1, -1):
        recent = [t.pair() for t in turns[-keep:]]
        older = turns[:-keep]
        if window.size(recent) >= window.MAX_BYTES:
            continue
        for width in (48, 24, 12, 6):
            lines = saved["lines"] + _lines(older[count:], width)
            record = dict(
                abridged=True,
                fromTurn=older[0].sequence,
                throughTurn=older[-1].sequence,
                omittedTurns=len(older) - len(lines),
                summary=lines,
            )
            if (
                window.size([record]) > window.SUMMARY_BYTES
                or window.size([record, *recent]) > window.MAX_BYTES
            ):
                continue
            if window.size([record]) >= window.size([t.pair() for t in older]):
                continue
            if not hit:
                await tx.put(owner, NAMESPACE, sid, saved)
            return window.Projection(
                [record, *recent],
                "DIGEST_REUSED" if hit else "DIGEST",
                len(lines),
                dict(id=fingerprint(saved), epochs=epochs),
            )
