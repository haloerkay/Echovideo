"""Immutable private notes envelopes. Only SQL may attach one to a live job."""

import hashlib
import json
import re
from datetime import datetime

from ..contracts import AgentError
from .bridge import check, digest, encode, now

MAX_BYTES = 1024 * 1024
UNAVAILABLE = "CONTENT_RESULT_UNAVAILABLE"


class NotesObjectIO:
    def __init__(self, svc, owner, job):
        self.vault = svc.vault
        self.root = digest([owner, job["id"], job["identity"], job["policy"], job["planDigest"]])
        self.generation = job["generation"]

    def _header(self, name, generation, quality):
        return dict(schemaVersion=1, root=self.root, stage=name, generation=generation, quality=quality)

    async def stage(self, name, data, *, quality=None):
        if not self.vault.backend:
            return data
        body = encode({**self._header(name, self.generation, quality), "body": data})
        check(0 < len(body) <= MAX_BYTES, "NOTES_DOCUMENT_TOO_LARGE")
        return {"_private": await self.vault.upload(body, verify=True)}

    @staticmethod
    async def pin(tx, row):
        if ref := row.get("_private"):
            # No network in this transaction. A failed CAS or expired lease leaves
            # the upload in the ordinary GC queue instead of making it visible.
            key = ref["key"]
            marker = await tx.get("_", "object_gc", key)
            check(marker and datetime.fromisoformat(marker["after"]) > now(), UNAVAILABLE, 503)
            await tx.delete("_", "object_gc", key)

    async def read(self, name, row, expected, *, quality=None):
        check(
            self.vault.backend
            and isinstance(row, dict)
            and set(row) == {"_private"}
            and digest(row) == expected,
            UNAVAILABLE,
            503,
        )
        ref = row["_private"]
        check(
            isinstance(ref, dict)
            and isinstance(ref.get("key"), str)
            and re.fullmatch("[0-9a-f]{32}", ref["key"])
            and type(ref.get("bytes")) is int
            and 0 < ref["bytes"] <= MAX_BYTES,
            UNAVAILABLE,
            503,
        )
        raw = await self.vault.io(self.vault.backend.get, ref["key"])
        check(
            len(raw) == ref["bytes"] and hashlib.sha256(raw).hexdigest() == ref.get("sha"), UNAVAILABLE, 503
        )
        try:
            envelope = json.loads(raw)
            data = envelope.pop("body")
            generation = envelope["generation"]
        except (KeyError, AttributeError, TypeError, ValueError, RecursionError):
            raise AgentError(UNAVAILABLE, 503) from None
        # Retries may retain committed inputs from earlier generations. A
        # published document must always match the exact publication generation.
        check(
            type(generation) is int
            and 1 <= generation <= self.generation
            and (quality is None or generation == self.generation)
            and envelope == self._header(name, generation, quality),
            UNAVAILABLE,
            503,
        )
        return data
