"""Memory-dependent assistant messages and their transcript copies.

Run records are immutable. Recheck the original dependencies in the owner's
transaction before returning a page, searching it, or delivering a copy.
"""

from . import chat_digest, memory
from .contracts import AgentError
from .ledger import fingerprint

HIDDEN = "[先前视频结果当前无权限，已隐藏]"
MAX_GRANTS = 50


def _require(condition):
    if not condition:
        raise AgentError("MEMORY_CONTEXT_CHANGED", 409)


def _direct(row):
    meta = row["meta"]
    grant = {}
    if refs := meta.get("memoryRefs"):
        # Never copy content, embeddings, titles or the generation prompt.
        fields = ("id", "version", "consentEpoch", "overview", "snapshotSequence")
        grant["refs"] = [{k: ref[k] for k in fields if k in ref} for ref in refs]
        grant["epochs"] = row.get("memoryEpochs")
    if overview := meta.get("memoryOverview"):
        grant["overview"] = overview
    if digest := meta.get("chatDigest"):
        grant["digest"] = digest.get("epochs")
    if "javaProjections" in meta:
        from .java_projections import proof

        grant["projection"] = proof(row)
    return grant


def _legacy(row):
    return (
        "read_history" in row.get("tools", [])
        and row["snapshot"]["status"] == "SUCCEEDED"
        and "historyMemory" not in row["meta"]
    )


def guarded(row):
    meta = row["meta"]
    return (
        _legacy(row)
        or "javaProjections" in meta
        or any(meta.get(key) for key in ("memoryRefs", "memoryOverview", "chatDigest", "historyMemory"))
    )


def extend(grants, additions):
    _require(isinstance(additions, list) and len(additions) <= MAX_GRANTS)
    for grant in additions:
        _require(isinstance(grant, dict) and grant)
        grants[fingerprint(grant)] = grant
        _require(len(grants) <= MAX_GRANTS)


class Visibility:
    """Caches last only for the current short transaction, never across users or pages."""

    def __init__(self, tx, owner):
        self.tx = tx
        self.owner = owner
        self.checked = set()
        self.conf = None
        self.older = {}

    async def validate(self, grants):
        _require(isinstance(grants, list) and len(grants) <= MAX_GRANTS)
        for grant in grants:
            key = fingerprint(grant)
            if key in self.checked:
                continue
            _require(
                isinstance(grant, dict)
                and grant
                and not grant.keys() - {"epochs", "refs", "overview", "digest", "projection"}
            )
            if self.conf is None:
                self.conf = await memory.settings(self.tx, self.owner)
            conf = self.conf
            epochs = [conf["consentEpoch"], conf["eraseEpoch"]]
            _require(conf["mode"] != "OFF")
            if "overview" in grant:
                _require(grant["overview"] == [conf["sequence"], *epochs])
            if "digest" in grant:
                _require(await chat_digest.authorized(self.tx, self.owner, grant["digest"]))
            if "projection" in grant:
                from .java_projections import validate

                await validate(self.tx, self.owner, conf, grant["projection"])
            if "refs" in grant or "epochs" in grant:
                refs = grant.get("refs")
                _require(grant.get("epochs") == epochs and isinstance(refs, list) and refs)
                _require(
                    all(
                        isinstance(r, dict)
                        and {"id", "version", "consentEpoch"} <= r.keys()
                        and (not r.get("overview") or "snapshotSequence" in r)
                        for r in refs
                    )
                )
                await memory.validate_refs(self.tx, self.owner, refs)
            self.checked.add(key)

    async def _dependencies(self, row):
        # Old copies never recorded which messages were quoted. Require the
        # entire bounded prefix; do not infer authority from answer text.
        prior = row["snapshot"]["turnSeq"] - 1 if _legacy(row) else 0
        _require(0 <= prior <= MAX_GRANTS)
        grants = {}
        while True:
            if direct := _direct(row):
                extend(grants, [direct])
            extend(grants, row["meta"].get("historyMemory", []))
            if not prior:
                return list(grants.values())
            sid, rid = row["snapshot"]["sessionId"], row.get("previous")
            _require(rid)
            if rid not in self.older:
                self.older[rid] = (
                    await self.tx.history_source(self.owner, rid)
                    if self.tx.normalized
                    else await self.tx.get(self.owner, "runs", rid)
                )
            row = self.older[rid]
            snap = row["snapshot"] if row else {}
            _require((snap.get("sessionId"), snap.get("runId"), snap.get("turnSeq")) == (sid, rid, prior))
            prior -= 1

    async def allowed(self, row):
        """Return the flattened proof, or None to withhold this assistant message."""
        try:
            grants = await self._dependencies(row)
            await self.validate(grants)
            return grants
        except AgentError as exc:
            if exc.code != "MEMORY_CONTEXT_CHANGED":
                raise
            return None


async def redact(tx, owner, page, rows):
    check = Visibility(tx, owner)
    visible = []
    for msg in page:
        row = rows[msg["runId"]]
        if msg["role"].lower() == "assistant" and guarded(row) and await check.allowed(row) is None:
            msg = {**msg, "text": HIDDEN}
        visible.append(msg)
    return visible
