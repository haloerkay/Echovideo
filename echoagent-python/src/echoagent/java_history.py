"""Pure projections of settled Java records. No grants, live operations or model state."""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from .business import SHANGHAI, java_length, valid_id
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


def bind_video(grants, vid, version):
    require(isinstance(version, str) and version.strip() and len(version) <= 128)
    current = grants[vid].setdefault("videoEvidence", dict(videoId=vid, sourceVersion=version))
    require(current["sourceVersion"] == version)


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
        elif kind != "reportCheckpoint":
            q = facts.get("request") or facts
            vid = str((q.get("query") or q).get("videoId"))
            require(vid in grants)
            if kind not in {"videoContent", "transcript"}:
                require(not grants[vid]["readable"])
            version = facts.get("sourceVersion") or (facts.get("asset") or {}).get("sourceVersion")
            if version or kind == "videoContent":
                bind_video(grants, vid, version)
        result[eid] = dict(
            id=eid, runId=r["run_id"], owner=dict(tenantId=p.tenant, userId=p.user), **{kind: facts}
        )
    # Historical Java checkpoints point to a run-local dataset, not a video ID.
    # Evidence IDs are random; the dependency may be later in the SQL result.
    for receipt in result.values():
        if checkpoint := receipt.get("reportCheckpoint"):
            dataset = result.get(checkpoint.get("evidenceId"), {}).get("analysis")
            classification = checkpoint.get("classification")
            require(dataset and isinstance(classification, dict))
            require(type(classification.get("offset")) is int and classification["offset"] >= 0)
            if ref := classification.get("videoEvidenceId"):
                video = result.get(ref, {}).get("videoContent")
                require(video and str(video["videoId"]) == str(dataset["query"]["videoId"]))
    return result


def artifacts(r, rows, raw_evidence, root):
    raw = {e["raw_artifact_id"]: e for e in raw_evidence}
    require(len(raw) == len(raw_evidence))
    items = []
    for item in rows:
        scoped(r, item)
        aid, media, sha = item["artifact_id"], item["media_type"], item["content_sha256"]
        require(item["status"] == "READY" and media in {"application/json", "text/html", "text/plain"})
        if media == "text/html":
            require(item["size_bytes"] <= 256 * 1024, OBJECT)
        body = body_at(root, item["object_key"], item["size_bytes"], sha)
        eid = item["source_evidence_id"]
        if entry := raw.pop(aid, None):
            require(media == "application/json" and entry["content_sha256"] == sha, OBJECT)
            require(fingerprint(decoded(body)) == fingerprint(decoded(entry["facts_json"])), OBJECT)
            require(eid in (None, entry["evidence_id"]))
            eid = entry["evidence_id"]
        if media == "text/html" and eid is None:
            # MysqlReportStore.describeReport supports one unambiguous final reference
            # for legacy reports without source_evidence_id. Never guess by row order.
            answer = decoded(r["snapshot_json"]).get("answer") or {}
            refs = set(answer.get("evidenceIds", []))
            require(len(refs) == 1)
            eid = refs.pop()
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
    interval = (0, 3_600_000)
    basis = draft.get("basis")
    if basis is not None:
        require(isinstance(basis, dict) and basis.get("videoEvidenceId"))
        require(not basis.keys() - {"videoEvidenceId", "feedbackEvidenceId", "itemTopics"})
        topics = basis.get("itemTopics")
        require(isinstance(topics, dict))
        answer = decoded(r["snapshot_json"]).get("answer") or {}
        for key, field in (("videoEvidenceId", "videoContent"), ("feedbackEvidenceId", "feedback")):
            if ref := basis.get(key):
                require(ref in answer.get("evidenceIds", []) and ref in receipts and field in receipts[ref])
                fact = receipts[ref][field]
                query = fact.get("request") or fact
                require(str((query.get("query") or query).get("videoId")) == vid)
        video = receipts[basis["videoEvidenceId"]]["videoContent"]
        start, end = video["startMs"], video["endMs"]
        require(type(start) is type(end) is int and 0 <= start < end)
        # Published items can reflect user edits accepted by CreatorPublicationService.
        # Only unedited previews are subject to the generation clip.
        if draft["state"] == "DRAFT":
            interval = (start, end)
    items = _checked(draft["items"], draft["kind"], interval)
    if basis:
        require(set(topics) == ({item["id"] for item in items} if basis.get("feedbackEvidenceId") else set()))
        for topic in topics.values():
            require(isinstance(topic, str) and re.fullmatch(r".{36}:T(?:[1-9][0-9]?|100)", topic))
            uid(topic[:36])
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


def feedback_object(ref, registered, root, archive):
    key = ref["key"]
    require(key in registered, OBJECT)
    if archive is not None:
        expires = datetime.fromisoformat(timestamp(registered[key]))
        require(expires > datetime.now(UTC), "JAVA_MIGRATION_EXPIRED")
        archive["expiresAt"] = min(expires, datetime.fromisoformat(archive["expiresAt"])).isoformat()
    return decoded(body_at(root, key, ref["bytes"], ref["sha256"]))


def _request(request):
    # Java Set serialization order can change across JVM restarts.
    require(isinstance(request, dict))
    sources = request.get("sources")
    require(isinstance(sources, list) and sources and set(sources) <= {"COMMENT", "DANMAKU"})
    require(len(sources) == len(set(sources)))
    return {**request, "sources": sorted(sources)}


def bind_feedback(r, job, binding, registered, root, archive, grants):
    """Check FeedbackAnalysis.Binding.from(asset), including a cached producer run."""
    source = decoded(job["asset_json"])
    if "key" in source:
        source = feedback_object(source, registered, root, archive)
    require(
        (source["tenantId"], source["userId"], source["producerRun"], source["jobId"])
        == (r["tenant_id"], r["owner_user_id"], job["run_id"], job["job_id"])
    )
    request = _request(binding["request"])
    require(_request(source["request"]) == request and request.get("rulesVersion"))
    snapshot = source["snapshot"]
    require(snapshot["version"] == "feedback-snapshot-v1")
    require(
        snapshot["contentHash"] == binding["snapshotHash"]
        and re.fullmatch("[0-9a-f]{64}", binding["snapshotHash"])
    )
    require(snapshot["dataAsOf"] == binding["dataAsOf"] and snapshot["counts"] == binding["counts"])
    require(snapshot.get("videoFallbackReason") == binding.get("videoFallbackReason"))
    require((source["model"], source["policyHash"]) == (binding["model"], binding["policyHash"]))
    vid = str(request["query"]["videoId"])
    require(vid in grants and not grants[vid]["readable"])
    video = source.get("video")
    fallback = snapshot.get("videoFallbackReason")
    if request["grounding"] == "VIDEO_GROUNDED" and not fallback:
        require(video and str(video["videoId"]) == vid)
        bind_video(grants, vid, video["sourceVersion"])
        if request.get("videoStartMs") is not None:
            require((request["videoStartMs"], request["videoEndMs"]) == (video["startMs"], video["endMs"]))
    else:
        require(not video)
        if fallback:
            require(request["grounding"] == "VIDEO_GROUNDED")
            require(fallback in {"VIDEO_MODEL_UNAVAILABLE", "VIDEO_MODEL_TIMEOUT"})
        else:
            require(request["grounding"] == "FEEDBACK_ONLY")


def _wall(value):
    try:
        wall = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        raise AgentError(BAD, 409) from None
    require(wall.tzinfo is None and not wall.microsecond)
    return wall.replace(tzinfo=SHANGHAI)


def _scope(report, binding, snapshot):
    req = _request(binding["request"])
    query = req["query"]
    require(
        req["rulesVersion"]
        in {"feedback-representatives-v1", "feedback-five-buckets-v2", "feedback-five-rerank-v1"}
    )
    require(snapshot["dataAsOf"] == report["dataAsOf"] == binding["dataAsOf"])
    scope = report["scope"]
    require(scope.get("video_id") == str(query["videoId"]) and scope.get("timezone") == "Asia/Shanghai")
    require(_request(scope)["sources"] == req["sources"])
    fallback = binding.get("videoFallbackReason")
    require(scope.get("video_fallback_reason") == fallback)
    require(scope.get("grounding") == ("FEEDBACK_ONLY" if fallback else req["grounding"]))
    require(scope.get("report_focus", "") == req.get("reportFocus", ""))
    start, end = _wall(query["start"]), _wall(query["end"])
    require((_wall(scope["start"]), _wall(scope["end"])) == (start, end))
    require(start < end and (end - start <= timedelta(days=30) or start == _wall("1970-01-01T00:00")))
    return start, end


def _original(unit, source, window):
    comment = source == "COMMENT"
    identifier = unit["id"]
    require(re.fullmatch(source[0] + r":[1-9][0-9]{0,18}", identifier))
    if window:
        require({"originalId", "author", "replyContext"} <= unit.keys())
    require(unit.get("originalId", identifier[2:]) == identifier[2:])
    try:
        at = datetime.fromisoformat(unit["createdAt"])
    except (ValueError, TypeError):
        raise AgentError(BAD, 409) from None
    require(at.tzinfo is not None and (not window or window[0] <= at < window[1]))
    likes, playback = unit.get("likeCount"), unit.get("playbackMs")
    require(likes is None or type(likes) is int and likes >= 0)
    require(playback is None or not comment and type(playback) is int and playback >= 0)
    require(type(unit.get("author", False)) is bool and type(unit.get("reply", False)) is bool)
    context = unit.get("replyContext", "")
    require(isinstance(context, str) and java_length(context) <= 65536)
    require(isinstance(unit["text"], str) and java_length(unit["text"]) <= 16384)
    return dict(
        text=unit["text"],
        source=source,
        likes=likes,
        playbackMs=playback,
        createdAt=unit["createdAt"],
        authorNickname=(unit.get("authorNickname") or "").strip() if comment else "",
        reply=comment and bool(unit.get("reply") or context.strip()),
    )


def creator_report(report):
    """Same public DTO and creatorCounts as FeedbackReportJson.forCreator."""
    view = project(
        report,
        "schemaVersion title summary topics otherTopics videoSummary scope dataAsOf videoCoverage unclassifiedExamples daily playback videoDetails keywords originalSearchPool overallSummary",
    )
    view["method"] = project(report.get("method", {}), "eligible_comments eligible_danmaku topics")
    require(all(type(n) is int and n >= 0 for n in view["method"].values()))
    return view


def _quotes(report):
    """Index only the displayed quotations. Do not retain private source user IDs."""
    selected = {}
    cards = report.get("topics", []) + report.get("otherTopics", [])
    for card in [*cards, {"representatives": report.get("unclassifiedExamples", [])}]:
        for rep in card["representatives"]:
            selected.setdefault(rep["id"], []).append((rep, False))
            for reply in rep.get("replies") or []:
                selected.setdefault(reply["id"], []).append((reply, True))
    return selected


def _check_quote(unit, quote, reply, manifest):
    from .feedback.materials import normalized

    text = normalized(unit["text"])
    context = unit["replyContext"]
    require(not unit["author"] and text and quote.get("likes") == unit.get("likeCount"))
    require(quote.get("excerpt", False) is (quote["text"] != text))
    if reply:
        require(unit["source"] == "COMMENT" and quote["text"] == text[:512])
        try:
            chain = json.loads(context, object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            raise AgentError(BAD, 409) from None
        require(isinstance(chain, list) and chain and isinstance(chain[0], dict))
        require(quote["parentId"] == "C:" + str(chain[0]["id"]))
        return
    require(quote["source"] == unit["source"] and quote.get("playbackMs") == unit.get("playbackMs"))
    require(quote.get("createdAt") in (None, unit["createdAt"]))
    for key, field, value in (("text", "clean_text", text), ("context", "replyContext", context)):
        selected = quote.get(key, "")
        ref = quote.get(key + "Provenance")
        if ref is None:
            require(selected == value)
        else:
            require(selected and value.startswith(selected))
            require(ref["memberId"] == unit["id"] and ref["field"] == field)
            require(ref["snapshotHash"] == manifest and ref["valueHash"] == digest(value))
            require(
                (ref["startCodePoint"], ref["endCodePoint"], ref["originalCodePoints"])
                == (0, len(selected), len(value))
            )


def report_json(r, job, refs, registered, root, binding, archive=None):
    """Recreate the creator view from REPORT_JSON and its immutable shared export."""

    def read(ref):
        return feedback_object(ref, registered, root, archive)

    by_step = _unique([(i["step"], decoded(i["result_json"])) for i in refs if i["state"] == "COMPLETE"])
    if "REPORT_JSON" not in by_step:
        return None
    require(job["phase"] == "READY" and binding["jobId"] == job["job_id"])
    require("SNAPSHOT" in by_step)
    snap = read(by_step["SNAPSHOT"])
    require(snap["version"] == "shared-feedback-snapshot-v1")
    require(
        (snap["tenantId"], snap["userId"], snap["runId"])
        == (r["tenant_id"], r["owner_user_id"], job["run_id"])
    )
    require(_request(snap["request"]) == _request(binding["request"]))
    report = read(by_step["REPORT_JSON"])
    require(report["schemaVersion"] == "feedback-report-json-v1")
    window = _scope(report, binding, snap) if "rulesVersion" in binding["request"] else None
    quotes = _quotes(report)
    pool = []
    sources = set(snap["request"]["sources"])
    require(sources == snap["partitions"].keys())
    ids, audience = set(), set()
    total_bytes = 0
    totals = dict(comments=0, danmaku=0, authorComments=0, authorDanmaku=0)
    for source in ("COMMENT", "DANMAKU"):
        if source not in sources:
            continue
        part = snap["partitions"][source]
        require(part["source"] == source)
        start, authors, users = len(pool), 0, set()
        for ref in part["chunks"]:
            total_bytes += ref["bytes"]
            require(total_bytes <= 64 * 1024 * 1024, OBJECT)
            for unit in read(ref)["units"]:
                require(unit["id"] not in ids and unit["source"] == source)
                ids.add(unit["id"])
                pool.append(_original(unit, source, window))
                for quote, reply in quotes.pop(unit["id"], []):
                    _check_quote(unit, quote, reply, by_step["SNAPSHOT"]["sha256"])
                if unit.get("author"):
                    authors += 1
                elif unit.get("userId") is not None:
                    require(isinstance(unit["userId"], str))
                    users.add(unit["userId"])
        audience.update(users)
        field, owner = ("comments", "authorComments") if source == "COMMENT" else ("danmaku", "authorDanmaku")
        totals[field], totals[owner] = len(pool) - start, authors
        expected = {k: v if k in (field, owner) else 0 for k, v in totals.items()}
        expected["uniqueAudience"] = len(users)
        require(field in part["counts"])
        _verify_counts(part["counts"], expected, window)
    totals["uniqueAudience"] = len(audience)
    require(not quotes)
    _verify_counts(snap["counts"], totals, window)
    if window:
        method = report["method"]
        for field in ("comments", "danmaku"):
            require(method.get("raw_" + field, totals[field]) == totals[field])
            require(method["eligible_" + field] <= totals[field])
        require(method["topics"] == len(report["topics"]) + len(report["otherTopics"]))
    return public(creator_report({**report, "originalSearchPool": pool}))


def _verify_counts(actual, expected, strict):
    require(all(type(v) is int and expected.get(k) == v for k, v in actual.items()))
    if strict:
        require(actual == expected)
