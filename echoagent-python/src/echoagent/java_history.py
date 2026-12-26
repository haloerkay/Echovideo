"""Pure projections of settled Java records. No grants, live operations or model state."""

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from .business import valid_id
from .contracts import AgentError
from .ledger import fingerprint
from .storage_relational import check_run
from .targets import VideoAccess

BAD = "JAVA_MIGRATION_INVALID"
BUSY = "JAVA_MIGRATION_NOT_DRAINED"
OBJECT = "JAVA_MIGRATION_OBJECT_MISMATCH"
SCHEMA = "JAVA_MIGRATION_SCHEMA_MISMATCH"
MISMATCH = "JAVA_MIGRATION_MISMATCH"
TERMINAL = {"SUCCEEDED", "NEEDS_INPUT", "FAILED", "CANCELLED"}


def require(condition, code=BAD):
    if not condition:
        raise AgentError(code, 409)


def uid(value):
    try:
        require(isinstance(value, str) and str(UUID(value)) == value)
        return value
    except ValueError:
        raise AgentError(BAD, 409) from None


def digest(data):
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def timestamp(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    require(isinstance(value, datetime))
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC).isoformat()


def _unique(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result))
    return result


def decoded(value):
    if isinstance(value, (str, bytes)):
        try:
            value = json.loads(value, object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            raise AgentError(BAD, 409) from None
    require(isinstance(value, dict))
    return value


def project(value, names):
    return {key: value[key] for key in names.split() if key in value}


# Defense in depth after field projection. Opaque provider settings, credentials
# and signed URLs have no place in a read-only historical run.
_PRIVATE = {
    "accesstoken",
    "authorization",
    "authorizationref",
    "cookie",
    "token",
    "apikey",
    "password",
    "refreshtoken",
    "secret",
    "credential",
    "credentials",
    "signedurl",
    "servicekey",
    "jwt",
    "grant",
    "grantid",
    "objectkey",
    "privatekey",
    "prompt",
    "reasoningcontent",
}
_SECRET = re.compile(
    r"(?i)-----BEGIN [A-Z ]*PRIVATE KEY|Bearer\s+[^\s]{8,}|(?:^|\W)eyJ[\w-]{10,}\.[\w-]+\.[\w-]+"
    r"|(?:[?&](?:x-amz-signature|signature|access_token)|api[_-]?key|password|secret_key)\s*[:=]\s*\S+"
)


def public(value):
    if isinstance(value, dict):
        for k, v in value.items():
            if re.sub(r"[_-]", "", k.lower()) in _PRIVATE:
                require(v in (None, "", False), "JAVA_MIGRATION_PRIVATE_DATA")
            public(v)
    elif isinstance(value, list):
        for item in value:
            public(item)
    elif isinstance(value, str):
        require(not _SECRET.search(value), "JAVA_MIGRATION_PRIVATE_DATA")
    else:
        require(value is None or type(value) in (int, float, bool))
    return value


def body_at(root, key, size, sha):
    require(root and isinstance(key, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,100}\.(json|html)", key), OBJECT)
    require(type(size) is int and 0 < size <= 1024 * 1024, OBJECT)
    try:
        root = Path(root).resolve(strict=True)
        path = root / key
        require(not path.is_symlink() and path.resolve(strict=True).parent == root and path.is_file(), OBJECT)
        with path.open("rb") as handle:
            data = handle.read(size + 1)
        require(len(data) == size and digest(data) == sha, OBJECT)
        return data.decode("utf-8")
    except (OSError, UnicodeError, RuntimeError):
        raise AgentError(OBJECT, 409) from None


def scoped(r, item):
    require(all(r[k] == item[k] for k in ("tenant_id", "owner_user_id", "session_id", "run_id")))


def access(r):
    raw = decoded(r["access_scope_json"])
    require((raw["tenantId"], raw["userId"]) == (r["tenant_id"], r["owner_user_id"]))
    owned = {str(vid) for vid in raw["videoIds"]}
    readable = {str(vid) for vid in raw.get("readableVideoIds", raw["videoIds"])}
    require(owned <= readable and all(valid_id(v) for v in readable))
    return {vid: VideoAccess(vid, vid not in owned).metadata() for vid in sorted(readable)}


def fact_type(facts):
    if fields := {
        "audio-transcript-v1": "transcript",
        "resource-lookup-v1": "lookup",
        "audience-report-checkpoint-v1": "reportCheckpoint",
        "video-comments-v1": "comments",
        "video-content-v1": "videoContent",
    }.get(facts.get("kind")):
        return fields
    if "jobId" in facts:
        return "feedback"
    if "query" in facts:
        return "analysis"
    require("videoId" in facts and "metric" in facts)
    return "data"


def evidence(r, rows, grants, p):
    result = {}
    for item in rows:
        scoped(r, item)
        eid = item["evidence_id"]
        require(eid not in result and item["raw_artifact_id"])
        facts = decoded(item["facts_json"])
        kind = fact_type(facts)
        if kind == "lookup":
            require(all(str(v) in grants for v in facts["videoIds"]))
        else:
            q = facts.get("request") or facts
            vid = str((q.get("query") or q).get("videoId"))
            require(vid in grants)
            if kind not in {"videoContent", "transcript"}:
                require(not grants[vid]["readable"])
            version = facts.get("sourceVersion") or (facts.get("asset") or {}).get("sourceVersion")
            if version:
                current = grants[vid].setdefault("videoEvidence", dict(videoId=vid, sourceVersion=version))
                require(current["sourceVersion"] == version)
        result[eid] = dict(
            id=eid, runId=r["run_id"], owner=dict(tenantId=p.tenant, userId=p.user), **{kind: facts}
        )
    return result


def artifacts(r, rows, raw_evidence, root):
    raw = {e["raw_artifact_id"]: e for e in raw_evidence}
    require(len(raw) == len(raw_evidence))
    items = []
    for item in rows:
        scoped(r, item)
        aid, media, sha = item["artifact_id"], item["media_type"], item["content_sha256"]
        require(item["status"] == "READY" and media in {"application/json", "text/html", "text/plain"})
        body = body_at(root, item["object_key"], item["size_bytes"], sha)
        eid = item["source_evidence_id"]
        if entry := raw.pop(aid, None):
            require(media == "application/json" and entry["content_sha256"] == sha, OBJECT)
            require(fingerprint(decoded(body)) == fingerprint(decoded(entry["facts_json"])), OBJECT)
            eid = entry["evidence_id"]
        if eid is not None:
            require(any(e["evidence_id"] == eid for e in raw_evidence))
        require(media != "text/html" or aid.startswith("rp_") and eid)
        items.append(dict(id=aid, name=aid, mediaType=media, evidenceId=eid, content=body, javaSha256=sha))
    require(not raw, OBJECT)
    return public(items)


def archive_draft(r, raw, p, grants, receipts):
    from .interaction import _checked

    draft = decoded(raw["payload"])
    require(draft["runId"] == r["run_id"] == raw["run_id"] and r["status"] == "SUCCEEDED")
    require((draft["tenantId"], draft["userId"]) == (r["tenant_id"], r["owner_user_id"]))
    vid = str(draft["videoId"])
    require(vid in grants and not grants[vid]["readable"])
    require(draft["state"] in {"DRAFT", "PUBLISHED"}, BUSY)
    # The same ID, text and playback bounds as CreatorDraft.validate. An
    # archived item never becomes a confirmable Python publication.
    _checked(draft["items"], draft["kind"], (0, 3_600_000))
    basis = draft.get("basis")
    if basis:
        require(set(basis.get("itemTopics", {})) <= {v["id"] for v in draft["items"]})
        require(not basis.get("itemTopics") or basis.get("feedbackEvidenceId"))
        for key, field in (("videoEvidenceId", "videoContent"), ("feedbackEvidenceId", "feedback")):
            if ref := basis.get(key):
                require(ref in receipts and field in receipts[ref])
                fact = receipts[ref][field]
                query = fact.get("request") or fact
                require(str((query.get("query") or query).get("videoId")) == vid)
    view = project(draft, "runId videoId kind state items basis")
    view.setdefault("basis", None)
    return public(dict(**view, tenantId=p.tenant, userId=p.user))


def archive_run(r, previous, messages, events, receipts, grants):
    rid, sid = uid(r["run_id"]), uid(r["session_id"])
    require(r["status"] in TERMINAL and not r.get("continuation_json"), BUSY)
    original = decoded(r["snapshot_json"])
    snap = project(
        original,
        "runId sessionId turnSeq status createdAt steps answer clarification errorCode traceId stopReason modelCalls route faqId faqVersion preparationCalls totalModelCalls backgroundModelCalls",
    )
    require(
        (snap["runId"], snap["sessionId"], snap["turnSeq"], snap["status"])
        == (rid, sid, r["turn_seq"], r["status"])
    )
    require(not original.get("operation"), BUSY)
    trace = snap.get("traceId") or r["trace_id"] or digest("java/" + rid)[:32]
    require(re.fullmatch("[a-f0-9]{32}", trace) and r["trace_id"] in (None, trace))
    snap.update(traceId=trace, task=None, preparation=None, operation=None)
    if original.get("task"):
        task = original["task"]
        require(task["runId"] == rid)
        snap["task"] = project(task, "runId originalQuery timezone businessDate")
        if spec := task.get("specification"):
            snap["task"]["specification"] = project(spec, "type conditions")
    if original.get("executionPolicy"):
        snap["executionPolicy"] = project(
            original["executionPolicy"], "contentHash semanticsVersion schemaVersion"
        )
    if snap.get("answer"):
        require(set(snap["answer"]["evidenceIds"]) <= receipts.keys())
    transcript = []
    for msg in messages:
        scoped(r, msg)
        require(digest(msg["content"]) == msg["content_sha256"])
        transcript.append(
            dict(
                id=uid(msg["message_id"]),
                runId=rid,
                role=msg["role"],
                sequence=msg["message_seq"],
                text=msg["content"],
                at=timestamp(msg["created_at"]),
            )
        )
    log = []
    require(len(events) == r["last_event_seq"] > 0)
    for e in events:
        scoped(r, e)
        data = decoded(e["payload_json"])
        if e["event_type"] == "ANSWER":
            require(data == snap.get("answer"))
        require(e["done_marker"] == (1 if e["event_type"] == "DONE" else None))
        require(data.get("run_id", rid) == rid)
        log.append(
            dict(sequence=e["event_seq"], type=e["event_type"], data=data, at=timestamp(e["created_at"]))
        )
    request = project(decoded(r["request_json"]), "message context")
    if previous:
        request["sessionId"] = sid
    if r["reply_to_run_id"]:
        request["replyToRunId"] = uid(r["reply_to_run_id"])
    meta = {"historyAccess": list(grants.values())}
    if len(grants) == 1:
        meta = next(iter(grants.values()))
    row = dict(
        snapshot=snap,
        request=request,
        key=r["idempotency_key"],
        previous=previous,
        events=log,
        messages=transcript,
        meta=meta,
        evidence=list(receipts.values()),
        tools=[],
        choice=None,
        phase="archived",
        model=None,
        exportTrace=False,
        deadline=timestamp(r["deadline_at"]),
        javaHistory=dict(
            version=r["version"],
            sourcePolicy=fingerprint(original.get("executionPolicy")),
            sourceSnapshot=fingerprint(original),
        ),
    )
    check_run(row, rid)
    return public(row)


def report_json(r, job, refs, registered, root, binding):
    """Recreate the creator view from REPORT_JSON and its immutable shared export."""

    def read(ref):
        key = ref["key"]
        require(key in registered, OBJECT)
        return decoded(body_at(root, key, ref["bytes"], ref["sha256"]))

    by_step = {i["step"]: decoded(i["result_json"]) for i in refs if i["state"] == "COMPLETE"}
    if "REPORT_JSON" not in by_step:
        return None
    require(job["phase"] == "READY" and binding["jobId"] == job["job_id"])
    snap = read(by_step["SNAPSHOT"])
    require(snap["version"] == "shared-feedback-snapshot-v1")
    require(
        (snap["tenantId"], snap["userId"], snap["runId"])
        == (r["tenant_id"], r["owner_user_id"], job["run_id"])
    )
    require(snap["request"] == binding["request"])
    report = read(by_step["REPORT_JSON"])
    require(report["schemaVersion"] == "feedback-report-json-v1")
    pool = []
    sources = set(snap["request"]["sources"])
    require(sources and sources <= {"COMMENT", "DANMAKU"} and sources == snap["partitions"].keys())
    ids = set()
    for source in ("COMMENT", "DANMAKU"):
        if source not in sources:
            continue
        part = snap["partitions"][source]
        require(part["source"] == source)
        start = len(pool)
        for ref in part["chunks"]:
            for unit in read(ref)["units"]:
                require(unit["id"] not in ids and unit["source"] == source)
                ids.add(unit["id"])
                pool.append(
                    dict(
                        text=unit["text"],
                        source=source,
                        likes=unit.get("likeCount"),
                        playbackMs=unit.get("playbackMs"),
                        createdAt=unit["createdAt"],
                        authorNickname=unit.get("authorNickname", ""),
                        reply=unit.get("reply", False),
                    )
                )
        field = "comments" if source == "COMMENT" else "danmaku"
        require(len(pool) - start == part["counts"][field] == snap["counts"][field])
    return public({**report, "originalSearchPool": pool})
