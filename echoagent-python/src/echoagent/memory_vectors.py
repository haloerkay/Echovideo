"""Owner-private, rebuildable embeddings of eligible preferences. Never cache a query."""

import asyncio
import base64
import struct
from dataclasses import dataclass

import httpx

from . import memory_semantic as semantic
from .contracts import AgentError
from .feedback.index import validate
from .ledger import fingerprint
from .memory_learning import SELF

CACHE = "memory_vectors"
CURRENT = "memory_vector_keys"
USAGE = "memoryVectorUsage"


async def invalidate(tx, owner, mid=None):
    """A single slot per item bounds storage even after repeated model upgrades."""
    if mid is None:
        for ns in (CACHE, CURRENT):
            for key in await tx.scan(owner, ns):
                await tx.delete(owner, ns, key)
        return
    if key := await tx.get(owner, CURRENT, mid):
        await tx.delete(owner, CACHE, key)
        await tx.delete(owner, CURRENT, mid)


def summary(rows, unnecessary_run_ids=()):
    """Negative labels come from the evaluator. A low score alone cannot establish necessity."""
    negatives = set(unnecessary_run_ids)
    totals = dict(embedding_requests=0, vector_hits=0, embedded_candidates=0, no_match_requests=0)
    unnecessary = 0
    for rid, row in rows.items():
        usage = row.get(USAGE, {})
        for key in totals:
            totals[key] += usage.get(key, 0)
        if rid in negatives:
            unnecessary += usage.get("embedding_requests", 0)
    return dict(**totals, unnecessary_requests=unnecessary)


def _record(key, item, vector):
    # MySQL JSON can round a double by one ULP. Preserve the exact normalized values
    # across both stores, including for integrity checks and comparisons near the cutoff.
    encoded = base64.b64encode(struct.pack(f">{len(vector)}d", *vector)).decode("ascii")
    return dict(vector=encoded, checksum=fingerprint([key, item["content"], encoded]))


def _cached(doc, key, item, dimensions):
    if not isinstance(doc, dict) or not isinstance(encoded := doc.get("vector"), str):
        return None
    if len(encoded) != 4 * ((8 * dimensions + 2) // 3):
        return None
    if doc.get("checksum") != fingerprint([key, item["content"], encoded]):
        return None
    try:
        vector = list(struct.unpack(f">{dimensions}d", base64.b64decode(encoded, validate=True)))
        validate(vector, dimensions)
        return vector
    except (ValueError, OverflowError, struct.error):
        return None


@dataclass(frozen=True)
class Index:
    store: object
    owner: str
    run_id: str
    settings: object

    def key(self, item):
        model = self.settings.memory_embedding_model
        dimensions = self.settings.memory_embedding_dimensions
        return fingerprint([self.owner, item["id"], item["version"], model, dimensions])

    async def _guard(self, tx, eligible):
        from .memory import settings, visible
        from .memory_recall import _embeddable
        from .memory_support import supported

        conf = await settings(tx, self.owner)
        row = await tx.get(self.owner, "runs", self.run_id)
        if (
            not row
            or row["snapshot"]["status"] != "RUNNING"
            or conf["mode"] != "ON"
            or row.get("memoryEpochs") != [conf["consentEpoch"], conf["eraseEpoch"]]
            or len(await supported(tx, self.owner, eligible)) != len(eligible)
        ):
            raise AgentError("MEMORY_CONTEXT_CHANGED", 409)
        for entry in eligible:
            content = entry["content"]
            if (
                content["scope"] != SELF
                or content["kind"] != "PREFERENCE"
                or not _embeddable(content["text"])
                or not visible(entry)
                or entry["sequence"] > row["memorySequence"]
                or entry != await tx.get(self.owner, "memory", entry["id"])
            ):
                raise AgentError("MEMORY_CONTEXT_CHANGED", 409)
        return row

    async def match(self, query, eligible, *, topic=None):
        """Called after lexical and privacy gates. A single local batch only contains cache misses."""
        cfg = self.settings
        if not (
            cfg.memory_vectors and cfg.share_preferences and 0 < len(eligible) <= semantic.MAX_CANDIDATES
        ):
            return None
        model, dims = cfg.memory_embedding_model, cfg.memory_embedding_dimensions
        queries = [query] if topic is None else [query, topic]
        async with self.store.transaction() as tx:
            row = await self._guard(tx, eligible)
            if row["request"]["message"].strip() != query or USAGE in row:
                return None
            cached, missing = {}, []
            for item in eligible:
                key = self.key(item)
                vector = _cached(await tx.get(self.owner, CACHE, key), key, item, dims)
                if vector is None:
                    missing.append(item)
                else:
                    cached[item["id"]] = vector
            inputs = [*queries, *(item["content"]["text"] for item in missing)]
            body = semantic.payload(model, inputs)
            if len(body) > semantic.MAX_INPUT_BYTES:
                return None
            # Reserve before dispatch. Usage contains counts only, with no copies of text or vectors.
            row[USAGE] = dict(embedding_requests=1, embedded_candidates=len(missing), vector_hits=len(cached))
            await tx.put(self.owner, "runs", self.run_id, row)
        try:
            async with asyncio.timeout(semantic.TIMEOUT):
                raw = await semantic._request(cfg.memory_embedding_port, body)
            vectors = semantic.vectors(raw, model, len(inputs), dims)
        except (TimeoutError, httpx.HTTPError, OSError, ValueError, OverflowError, RecursionError):
            vectors = None
        async with self.store.transaction() as tx:
            row = await self._guard(tx, eligible)
            if vectors is None:
                return None
            for item, vector in zip(missing, vectors[len(queries) :], strict=True):
                mid, key = item["id"], self.key(item)
                await invalidate(tx, self.owner, mid)
                await tx.put(self.owner, CACHE, key, _record(key, item, vector))
                await tx.put(self.owner, CURRENT, mid, key)
                cached[mid] = vector
            ordered = [*vectors[: len(queries)], *(cached[v["id"]] for v in eligible)]
            hit = semantic.best(ordered, cfg.memory_embedding_min_cosine, verify_topic=topic is not None)
            row[USAGE]["no_match_requests"] = int(hit is None)
            await tx.put(self.owner, "runs", self.run_id, row)
            return hit
