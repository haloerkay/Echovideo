"""Read-only projections of Java NotesPublicationService publications.

Only a settled publication and its admission bindings cross the boundary.
An imported document never becomes a runnable job or a processing grant.
"""

import hashlib
import json
import re

from . import java_history as h
from .business import java_length, valid_id
from .contracts import AgentError
from .java_history import require
from .ledger import fingerprint
from .video.synthesis import draft

# NotesDocument.contentDigest uses Java record type names, component order
# and length-prefixed UTF-8 tokens, independent of Jackson/MySQL JSON order.
_PACKAGE = "com.tianmu.agent.video."
_LAYOUT = {
    "NotesDocument": "schemaVersion title overview keyPoints sections conclusions coverage",
    "NotesDocument$Section": "id title range blocks uncertainties",
    "NotesDocument$Block": "kind text items rows citations",
    "NotesDocument$Citation": "unitId modality range sourceDigest",
    "NotesCoverage": "asset durationMs policyDigest units",
    "NotesCoverage$Unit": "id asset owned dependency audio visual audioDigest visualDigest sampledAtMs",
    "NotesCoverage$Range": "startMs endMs",
    "ContentAssetKey": "tenantId videoId sourceVersion authorizationDomain revocationEpoch",
}
_RECORD = {
    "sections": "NotesDocument$Section",
    "blocks": "NotesDocument$Block",
    "citations": "NotesDocument$Citation",
    "coverage": "NotesCoverage",
    "units": "NotesCoverage$Unit",
    "range": "NotesCoverage$Range",
    "owned": "NotesCoverage$Range",
    "dependency": "NotesCoverage$Range",
    "asset": "ContentAssetKey",
}


def _tokens(value, kind):
    if isinstance(value, list):
        yield f"list:{len(value)}"
        for item in value:
            yield from _tokens(item, kind)
    elif kind:
        names = _LAYOUT[kind].split()
        require(isinstance(value, dict) and value.keys() == set(names))
        yield _PACKAGE + ("content." if kind == "ContentAssetKey" else "notes.") + kind
        for name in names:
            yield name
            yield from _tokens(value[name], _RECORD.get(name))
    else:
        require(type(value) in (int, str))
        yield str(value)


def _hash(tokens):
    result = hashlib.sha256()
    for value in tokens:
        data = str(value).encode("utf-8")
        result.update(len(data).to_bytes(4, "big"))
        result.update(data)
    return result.hexdigest()


def document_digest(document):
    return _hash(_tokens(document, "NotesDocument"))


def _sha(s):
    return isinstance(s, str) and bool(re.fullmatch("[a-f0-9]{64}", s))


def _text(value):
    return (
        isinstance(value, str)
        and 0 < java_length(value) <= 128
        and value == value.strip()
        and value.isprintable()
    )


def _admission(job, p):
    request = h.decoded(job["request_json"])
    asset, duration, policy = request["asset"], request["durationMs"], request["policy"]
    require(
        (request["tenantId"], request["userId"]) == (job["tenant_id"], job["user_id"])
        and request["tenantId"] == asset["tenantId"] == p.tenant
        and valid_id(asset["videoId"])
        and _sha(asset["sourceVersion"])
        and asset["authorizationDomain"] == "public"
        and type(asset["revocationEpoch"]) is int
        and 0 <= asset["revocationEpoch"] < 2**63
        and type(duration) is int
        and 0 < duration <= 3_600_000
        and _text(request["idempotencyKey"])
    )
    fields = ("language", "schemaVersion", "analysisVersion", "generationVersion")
    require(
        all(_text(policy[k]) for k in fields)
        and type(policy["segmentMs"]) is int
        and 1000 <= policy["segmentMs"] <= 110000
        and type(policy["overlapMs"]) is int
        and 0 <= policy["overlapMs"] <= 5000
        and type(policy["budgetMicros"]) is int
        and policy["budgetMicros"] == job["budget_micros"] > 0
        and 0 <= job["used_micros"] <= job["budget_micros"]
        and job["reserved_micros"] == 0
        and job["generation"] > 0
        and job["version"] >= 0
    )
    identity = (asset["videoId"], asset["sourceVersion"], "public", asset["revocationEpoch"], duration)
    root = _hash(
        (
            p.tenant,
            job["user_id"],
            *identity,
            *(policy[k] for k in fields),
            policy["segmentMs"],
            policy["overlapMs"],
            policy["budgetMicros"],
        )
    )
    require(root == job["root_key"])
    return request


def _plan(request):
    """NotesCoordinator.sourcePlan, serialized in Java PlanUnit component order."""
    asset, duration, policy = request["asset"], request["durationMs"], request["policy"]
    source = _hash(
        [asset[k] for k in ("tenantId", "videoId", "sourceVersion", "authorizationDomain", "revocationEpoch")]
        + [duration]
    )
    step, overlap = policy["segmentMs"], policy["overlapMs"]
    require(len(range(0, duration, step)) <= 10000)
    units = []
    for start in range(0, duration, step):
        end = min(duration, start + step)
        for stage in ("TRANSCRIBE", "VISION"):
            units.append(
                dict(
                    unitKey=f"{stage.lower()}:{start}",
                    stage=stage,
                    startMs=start,
                    endMs=end,
                    dependencyStartMs=max(0, start - overlap),
                    dependencyEndMs=min(duration, end + overlap),
                    inputDigest=source,
                )
            )
    return _hash([json.dumps(units, separators=(",", ":"))])


def _coverage(request, doc):
    coverage = doc["coverage"]
    asset, duration, policy = request["asset"], request["durationMs"], request["policy"]
    segment, overlap = policy["segmentMs"], policy["overlapMs"]
    units = coverage["units"]
    require(
        coverage["asset"] == asset
        and coverage["durationMs"] == duration
        and coverage["policyDigest"] == _hash([policy["analysisVersion"]])
        and isinstance(units, list)
        and len(units) == len(range(0, duration, segment)) <= 10000
    )
    for start, unit in zip(range(0, duration, segment), units, strict=True):
        end = min(duration, start + segment)
        low, high = max(0, start - overlap), min(duration, end + overlap)
        samples = unit["sampledAtMs"]
        require(
            unit["id"] == f"clip:{start}:{end}"
            and unit["asset"] == asset
            and unit["owned"] == dict(startMs=start, endMs=end)
            and unit["dependency"] == dict(startMs=low, endMs=high)
            and unit["audio"] in ("TRANSCRIBED", "NO_SPEECH", "NO_AUDIO_TRACK")
            and unit["visual"] in ("SAMPLED", "NO_VISUAL_TRACK")
            # NotesDocument requires an observable citation per covered unit.
            # A manifest can prove absence but cannot substitute for content.
            and (unit["audio"] == "TRANSCRIBED" or unit["visual"] == "SAMPLED")
            and _sha(unit["audioDigest"])
            and _sha(unit["visualDigest"])
            and isinstance(samples, list)
            and len(samples) <= 256
            and all(type(t) is int and low <= t < high for t in samples)
            and samples == sorted(set(samples))
            and (any(start <= t < end for t in samples) if unit["visual"] == "SAMPLED" else not samples)
        )
    # Java NotesSynthesisService and the native builder derive section IDs,
    # ranges and citation digests from the coverage, never from generated text.
    try:
        require(draft(doc, coverage) == doc)
    except AgentError:
        raise AgentError(h.BAD, 409) from None


def _publication(job, request, row, root):
    jid, generation, plan = job["job_id"], job["generation"], job["plan_digest"]
    ref = h.decoded(row["reference_json"])
    quality = h.decoded(row["quality_json"])
    expected = job["document_digest"]
    require(
        row["root_id"] == jid
        and row["generation"] == generation
        and _sha(plan)
        and row["plan_digest"] == plan == _plan(request)
        and _sha(row["source_snapshot_digest"])
        and _sha(row["quality_policy_digest"])
        and _sha(expected)
        and expected == row["document_digest"] == ref["documentDigest"]
        and quality
        == dict(
            documentDigest=expected, policyDigest=row["quality_policy_digest"], passed=True, majorIssues=[]
        )
        and quality["passed"] is True
        and not job["error_code"]
    )
    name = "notes-" + _hash([jid, generation, plan, ref["sha256"]]) + ".json"
    require(name == ref["objectKey"], h.OBJECT)
    envelope = h.decoded(h.body_at(root, name, ref["bytes"], ref["sha256"]))
    doc = envelope["document"]
    require(
        fingerprint(envelope)
        == fingerprint(
            dict(
                schemaVersion=1,
                rootId=jid,
                generation=generation,
                planDigest=plan,
                document=doc,
                quality=quality,
                qualityPolicyDigest=row["quality_policy_digest"],
            )
        )
        and document_digest(doc) == expected,
        h.OBJECT,
    )
    _coverage(request, doc)
    return h.public(doc)


async def _project(importer, job):
    jid = h.uid(job["job_id"])
    p = importer.actor(dict(tenant_id=job["tenant_id"], owner_user_id=job["user_id"]))
    request = _admission(job, p)
    identity = dict(asset=request["asset"], durationMs=request["durationMs"])
    header = dict(
        id=jid,
        owner=p.owner,
        identity=identity,
        status=job["status"],
        generation=job["generation"],
        version=job["version"],
        root=job["root_key"],
    )
    if job["status"] == "READY":
        rows = await importer.rows(
            "SELECT * FROM agent_video_notes_document WHERE root_id=:jid AND generation=:generation",
            jid=jid,
            generation=job["generation"],
        )
        require(len(rows) == 1)
        doc = _publication(job, request, rows[0], importer.root)
        header.update(
            planDigest=job["plan_digest"],
            documentDigest=job["document_digest"],
            sourceDigest=rows[0]["source_snapshot_digest"],
            quality=h.decoded(rows[0]["quality_json"]),
            objectSha=h.decoded(rows[0]["reference_json"])["sha256"],
            bodyHash=fingerprint(doc),
        )
        await importer.put(p.owner, "java_notes_document", jid, doc)
        importer.counts["notes_documents"] += 1
    else:
        require(
            job["status"] in {"FAILED", "EXPIRED", "STALE", "REVOKED"} and not job["document_digest"], h.BUSY
        )
    await importer.put(p.owner, "java_notes_job", jid, {**header, "seal": fingerprint(header)})
    importer.counts["notes_jobs"] += 1
    return header, request["idempotencyKey"]


async def import_notes(importer):
    """Use the existing target transaction. Keep aliases, never persist raw request keys."""
    tables = importer.stats["tables"]
    if not any(tables["agent_video_notes_" + t] for t in ("job", "binding", "document")):
        return
    # Keep only the small owner/root references here, not requests or large objects.
    jobs, pending, by_asset = {}, set(), {}
    last = ""
    while True:
        batch = await importer.rows(
            "SELECT * FROM agent_video_notes_job WHERE job_id>:last ORDER BY job_id LIMIT 128", last=last
        )
        if not batch:
            break
        for job in batch:
            try:
                header, key = await _project(importer, job)
            except (KeyError, TypeError, ValueError, IndexError, AttributeError):
                raise AgentError(h.BAD, 409) from None
            last, owner = header["id"], header["owner"]
            jobs[last] = job["tenant_id"], job["user_id"], owner, _hash([header["root"]])
            pending.add((last, h.digest(key)))
            if header["status"] == "READY":
                slot = owner, fingerprint(header["identity"])
                by_asset[slot] = last if slot not in by_asset else None

    for (owner, asset), jid in sorted(by_asset.items()):
        # Distinct generator policies can own separate historical roots. In
        # that case only the original job ID can identify a publication.
        await importer.put(owner, "java_notes_asset", asset, {"id": jid})
    cursor = {}
    while True:
        aliases = await importer.rows(
            "SELECT * FROM agent_video_notes_binding "
            + ("WHERE (tenant_id,user_id,idempotency_key) > (:t,:u,:k) " if cursor else "")
            + "ORDER BY tenant_id,user_id,idempotency_key LIMIT 128",
            **cursor,
        )
        if not aliases:
            break
        for ref in aliases:
            jid, key = ref["job_id"], ref["idempotency_key"]
            require(jid in jobs and _text(key))
            tenant, user, owner, expected = jobs[jid]
            require((tenant, user, expected) == (ref["tenant_id"], ref["user_id"], ref["request_digest"]))
            pending.discard((jid, h.digest(key)))
            await importer.put(owner, "java_notes_key", h.digest(key), {"id": jid})
            importer.counts["notes_bindings"] += 1
            cursor = dict(t=tenant, u=user, k=key)
    require(
        not pending
        and len(jobs) == tables["agent_video_notes_job"]
        and importer.counts["notes_bindings"] == tables["agent_video_notes_binding"]
        and importer.counts["notes_documents"] == tables["agent_video_notes_document"],
        h.MISMATCH,
    )


async def historical(v, p, identity, jid, operation, key):
    """Resolve only an immutable match. Never pass the result to the native scheduler."""
    from .video.bridge import changed, check
    from .video.notes import status

    store, owner = v.svc.store, p.owner
    vid = identity["asset"]["videoId"]
    async with store.transaction() as tx:
        if not jid:
            if operation == "create":
                ref = await tx.get(owner, "java_notes_key", h.digest(key))
            else:
                ref = await tx.get(owner, "java_notes_asset", fingerprint(identity))
            if ref is None:
                return None
            jid = ref.get("id")
            check(jid, "NOTES_SOURCE_CONFLICT", 409)
        job = await tx.get(owner, "java_notes_job", jid)
        if job is None and operation not in {"lookup", "create"}:
            return None
        check(
            isinstance(job, dict)
            and job.get("id") == jid
            and job.get("owner") == owner
            and job.get("seal") == fingerprint({k: v for k, v in job.items() if k != "seal"}),
            "NOTES_SOURCE_CONFLICT",
            409,
        )
        if operation == "create":
            check(job["identity"] == identity, "NOTES_IDEMPOTENCY_CONFLICT", 409)
        check(job["identity"]["asset"]["videoId"] == vid, "NOTES_NOT_FOUND")
        changed(job["identity"] == identity)
        check(operation != "retry", "NOTES_RETRY_UNAVAILABLE", 409)
        if operation != "document":
            return status(identity, job)
        check(job["status"] == "READY", "NOTES_NOT_READY")
        doc = await tx.get(owner, "java_notes_document", jid)

    try:
        receipt = job["quality"]
        valid = (
            fingerprint(doc) == job["bodyHash"]
            and document_digest(doc) == job["documentDigest"] == receipt["documentDigest"]
            and receipt["passed"] is True
            and receipt["majorIssues"] == []
            and doc["coverage"]["asset"] == identity["asset"]
            and doc["coverage"]["durationMs"] == identity["durationMs"]
        )
    except (AgentError, KeyError, AttributeError, TypeError, ValueError, RecursionError):
        valid = False
    check(valid, "NOTES_SOURCE_CONFLICT", 409)
    changed(await v.identity(p, vid) == identity)
    async with store.transaction() as tx:
        check(
            await tx.get(owner, "java_notes_job", jid) == job
            and await tx.get(owner, "java_notes_document", jid) == doc,
            "NOTES_SOURCE_CONFLICT",
            409,
        )
    return doc
