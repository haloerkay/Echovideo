"""Explicit owner review of local suggestions. Even confirmation never changes a memory."""

import unicodedata
from datetime import UTC, datetime, timedelta

from . import memory_learning as learning
from .contracts import AgentError
from .ledger import fingerprint
from .native_dialog import sensitive

REVIEWS = "memory_reviews"
MAX_ITEMS = 128
STALE_AFTER = timedelta(days=180)
PENDING = "PENDING_REVIEW"
DECISIONS = {"CONFIRM": "CONFIRMED", "REJECT": "REJECTED"}


async def invalidate(tx, owner, mid=None):
    for key, record in (await tx.scan(owner, REVIEWS)).items():
        if mid is None or any(ref["id"] == mid for ref in record["items"]):
            await tx.delete(owner, REVIEWS, key)


async def _actor(svc, principal):
    if not svc.settings.memory_consolidation:
        raise AgentError("NOT_FOUND", 404)
    # Offline callers cannot select an arbitrary owner by constructing a Principal.
    current = await svc.bridge.principal(principal.token)
    if current.owner != principal.owner:
        raise AgentError("FORBIDDEN", 403)
    return current.owner


async def _candidates(tx, owner):
    from .memory import settings, visible
    from .memory_sources import ORIGINS

    conf = await settings(tx, owner)
    if conf["mode"] != "ON":
        raise AgentError("MEMORY_DISABLED")
    entries = sorted(
        (
            item
            for item in (await tx.scan(owner, "memory")).values()
            if visible(item)
            and item["content"]["scope"] == learning.SELF
            and not sensitive(item["content"]["text"])
        ),
        key=lambda item: (-item["sequence"], item["id"]),
    )
    selected, bindings = [], {}
    for item in entries[:MAX_ITEMS]:
        origin = await tx.get(owner, ORIGINS, item["id"])
        if origin:
            session = await tx.get(owner, "sessions", origin["session"])
            if origin["version"] != item["version"] or not session or origin["run"] not in session["runs"]:
                continue
        priority = 0 if not origin else 1 if origin["explicit"] else 2
        ref = dict(id=item["id"], version=item["version"], origin=("MANUAL", "EXPLICIT", "AUTO")[priority])
        # An explicit reaffirmation can replace a source session without incrementing the public version.
        bindings[item["id"]] = fingerprint([item, origin])
        selected.append((priority, ref, item["content"], origin))
    # Stable sort keeps the newest among equally authoritative sources.
    selected.sort(key=lambda item: item[0])
    proposals = {}

    def propose(action, *refs):
        keys = [bindings[ref["id"]] for ref in refs]
        key = fingerprint(["memory-review-v1", owner, conf["consentEpoch"], action, keys])
        proposals[key] = dict(id=key, action=action, items=list(refs), status=PENDING)

    texts, identities, fields = {}, {}, {}
    now = datetime.now(UTC)
    for _, ref, content, origin in selected:
        kind, text = content["kind"], content["text"]
        normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
        identity = learning.identity(kind, text)
        if other := texts.get((kind, normalized)):
            propose("DUPLICATE", other, ref)
        elif identity and (other := identities.get((kind, identity))):
            propose("MERGE", other, ref)
        elif identity and (other := fields.get((kind, identity[0]))):
            propose("CONFLICT", other, ref)
        texts.setdefault((kind, normalized), ref)
        if identity:
            identities.setdefault((kind, identity), ref)
            fields.setdefault((kind, identity[0]), ref)
        if ref["origin"] == "AUTO" and now - datetime.fromisoformat(origin["observed"]) >= STALE_AFTER:
            propose("STALE", ref)
    return proposals


async def _active(tx, owner, *, generate=False):
    proposals = await _candidates(tx, owner)
    saved = await tx.scan(owner, REVIEWS)
    if generate:
        for key in saved.keys() - proposals.keys():
            await tx.delete(owner, REVIEWS, key)
    result = {}
    for key, proposal in proposals.items():
        old = saved.get(key)
        if old is not None:
            if {**old, "status": PENDING} != proposal or old["status"] not in {PENDING, *DECISIONS.values()}:
                raise AgentError("STORAGE_CORRUPT", 503)
            result[key] = old
        elif generate:
            await tx.put(owner, REVIEWS, key, proposal)
            result[key] = proposal
    return result


async def generate(svc, principal):
    """One atomic pass. An interrupted pass can be replayed without duplicating reviews."""
    owner = await _actor(svc, principal)
    async with svc.store.transaction() as tx:
        return list((await _active(tx, owner, generate=True)).values())


async def list_reviews(svc, principal):
    owner = await _actor(svc, principal)
    async with svc.store.transaction() as tx:
        return list((await _active(tx, owner)).values())


async def review(svc, principal, review_id, decision):
    """Record a decision about a live proposal. Apply edits separately via the versioned owner API."""
    owner = await _actor(svc, principal)
    if decision not in DECISIONS:
        raise AgentError("INVALID_REQUEST")
    async with svc.store.transaction() as tx:
        item = (await _active(tx, owner)).get(review_id)
        if not item:
            raise AgentError("MEMORY_NOT_FOUND", 404)
        state = DECISIONS[decision]
        if item["status"] == state:
            return item
        if item["status"] != PENDING:
            raise AgentError("MEMORY_VERSION_CONFLICT", 409)
        item["status"] = state
        await tx.put(owner, REVIEWS, review_id, item)
        return item
