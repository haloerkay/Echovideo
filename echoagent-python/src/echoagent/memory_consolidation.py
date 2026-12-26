"""Owner review and a separate, opt-in versioned application. Review alone never edits data."""

import re
import unicodedata
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from . import memory_learning as learning
from .contracts import AgentError
from .ledger import fingerprint
from .native_dialog import sensitive

REVIEWS = "memory_reviews"
MAX_ITEMS = 128
STALE_AFTER = timedelta(days=180)
PENDING = "PENDING_REVIEW"
DECISIONS = {"CONFIRM": "CONFIRMED", "REJECT": "REJECTED"}
_MEMORY_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


async def invalidate(tx, owner, mid=None):
    if mid is None:
        from .memory_maintenance import clear

        await clear(tx, owner)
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


async def _live_origins(tx, owner, origins):
    """Validate session membership in a batch, without materializing SQL session histories."""
    if not origins:
        return set()
    if tx.normalized:
        from .storage_relational import runs

        return set(
            (
                await tx.execute(
                    select(runs.c.session_id, runs.c.run_id).where(
                        runs.c.owner == owner, runs.c.run_id.in_({o["run"] for o in origins.values()})
                    )
                )
            )
            .tuples()
            .all()
        )
    sessions = await tx.get_many(owner, "sessions", {o["session"] for o in origins.values()})
    return {
        (o["session"], o["run"])
        for o in origins.values()
        if o["run"] in sessions.get(o["session"], {}).get("runs", ())
    }


async def _pages(tx, owner):
    """Page the owner/name primary key; retain no cross-page memory bodies."""
    from .memory import visible
    from .memory_sources import ORIGINS
    from .memory_support import supported
    from .store import docs

    after = ""
    while True:
        batch = (
            await tx.execute(
                select(docs.c.name, docs.c.body)
                .where(
                    docs.c.owner == owner,
                    docs.c.namespace == "memory",
                    docs.c.name > after,
                    docs.c.body["content", "scope", "type"].as_string() == "USER",
                )
                .order_by(docs.c.name)
                .limit(MAX_ITEMS)
            )
        ).all()
        if not batch:
            return
        entries = []
        for mid, item in batch:
            if mid != item["id"]:
                raise AgentError("STORAGE_CORRUPT", 503)
            content = item["content"]
            if visible(item) and content["scope"] == learning.SELF and not sensitive(content["text"]):
                entries.append(item)
        valid = await supported(tx, owner, entries)
        origins = await tx.get_many(owner, ORIGINS, [item["id"] for item in valid]) if valid else {}
        live = await _live_origins(tx, owner, origins)
        for item in valid:
            origin = origins.get(item["id"])
            if origin and (
                origin["version"] != item["version"] or (origin["session"], origin["run"]) not in live
            ):
                continue
            yield item, origin
        if len(batch) < MAX_ITEMS:
            return
        after = batch[-1].name


async def _candidates(tx, owner):
    from .memory import settings

    await tx.guard_owner(owner)
    conf = await settings(tx, owner)
    if conf["mode"] != "ON":
        raise AgentError("MEMORY_DISABLED")
    selected, bindings = [], {}
    async for item, origin in _pages(tx, owner):
        priority = 0 if not origin else 1 if origin["explicit"] else 2
        ref = dict(id=item["id"], version=item["version"], origin=("MANUAL", "EXPLICIT", "AUTO")[priority])
        # An explicit reaffirmation can replace a source session without incrementing the public version.
        bindings[item["id"]] = fingerprint([item, origin])
        content = item["content"]
        kind, text = content["kind"], content["text"]
        normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
        identity = learning.identity(kind, text)
        exact = fingerprint([kind, normalized])
        equivalent = fingerprint([kind, identity]) if identity else None
        field = (kind, identity[0]) if identity else None
        observed = origin["observed"] if priority == 2 else None
        order = (priority, -item["sequence"], item["id"])
        selected.append((order, ref, exact, equivalent, field, observed, content["expiresAt"]))
    # Rank across pages so that an old manual anchor still wins.
    selected.sort(key=lambda item: item[0])
    proposals = {}

    def propose(action, *refs):
        keys = [bindings[ref["id"]] for ref in refs]
        key = fingerprint(["memory-review-v1", owner, conf["consentEpoch"], action, keys])
        proposals[key] = dict(id=key, action=action, items=list(refs), status=PENDING)

    texts, identities, fields = {}, {}, {}
    now = datetime.now(UTC)
    for _, ref, exact, equivalent, field, observed, expiry in selected:
        if expiry and datetime.fromisoformat(expiry) <= now:
            continue
        if other := texts.get(exact):
            propose("DUPLICATE", other, ref)
        elif equivalent and (other := identities.get(equivalent)):
            propose("MERGE", other, ref)
        elif field and (other := fields.get(field)):
            propose("CONFLICT", other, ref)
        texts.setdefault(exact, ref)
        if equivalent:
            identities.setdefault(equivalent, ref)
            fields.setdefault(field, ref)
        if observed and now - datetime.fromisoformat(observed) >= STALE_AFTER:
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


async def apply_confirmed(svc, principal, review_id, expected_versions, *, discard=None):
    """Keep the preferred entry verbatim and retire one explicitly reviewed derived entry.

    Only equivalent pairs have a default target. For a stale entry or a conflict
    the owner must also identify which entry to discard. Hand-written records
    can only be changed through the ordinary individual memory controls.
    """
    from .memory import _write_locked, settings

    owner = await _actor(svc, principal)
    if (
        not isinstance(review_id, str)
        or not re.fullmatch("[0-9a-f]{64}", review_id)
        or not isinstance(expected_versions, dict)
        or not 1 <= len(expected_versions) <= 2
        or any(
            not isinstance(mid, str)
            or not _MEMORY_ID.fullmatch(mid)
            or type(v) is not int
            or not 0 < v < 2**63
            for mid, v in expected_versions.items()
        )
        or (discard is not None and (not isinstance(discard, str) or discard not in expected_versions))
    ):
        raise AgentError("INVALID_REQUEST")
    versions = dict(expected_versions)
    # The slash is deliberately outside the public Idempotency-Key alphabet.
    key = "review/" + review_id
    digest = fingerprint([review_id, sorted(versions.items()), discard])
    async with svc.store.transaction() as tx:
        await tx.guard_owner(owner)
        if (await settings(tx, owner))["mode"] != "ON":
            raise AgentError("MEMORY_DISABLED")
        if prior := await tx.get(owner, "memory_keys", key):
            if prior["digest"] != digest:
                raise AgentError("MEMORY_VERSION_CONFLICT", 409)
            return prior["receipt"]
        # Recompute after locking, including consent, origins and same-version
        # reaffirmations. Never authorize a write from a saved suggestion alone.
        current = (await _active(tx, owner)).get(review_id)
        if not current:
            if not await tx.get_many(owner, "memory", versions):
                raise AgentError("MEMORY_NOT_FOUND", 404)
            raise AgentError("MEMORY_VERSION_CONFLICT", 409)
        refs = current["items"]
        if current["status"] != "CONFIRMED" or versions != {r["id"]: r["version"] for r in refs}:
            raise AgentError("MEMORY_VERSION_CONFLICT", 409)
        target = refs[-1]
        mid = target["id"]
        if target["origin"] == "MANUAL":
            raise AgentError("MEMORY_VERSION_CONFLICT", 409)
        if discard != mid and (discard is not None or current["action"] not in {"DUPLICATE", "MERGE"}):
            raise AgentError("INVALID_REQUEST")
        old = await tx.get(owner, "memory", mid)
        if discard is None:
            # A shorter retention policy would silently lose the preference later.
            kept = await tx.get(owner, "memory", refs[0]["id"])
            until = kept["content"]["expiresAt"]
            prior_until = old["content"]["expiresAt"]
            if until and (
                not prior_until or datetime.fromisoformat(until) < datetime.fromisoformat(prior_until)
            ):
                raise AgentError("INVALID_REQUEST")
        return await _write_locked(tx, owner, "DELETE", key, digest, mid, versions[mid], None, old)
