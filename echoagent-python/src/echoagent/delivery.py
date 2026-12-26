"""Validate the same outcome at the graph boundary and at atomic commit.

Only the ledger assigns owner and run to local evidence IDs. Historical source
references live inside a checked receipt and never replace those bindings.
"""

import re
from datetime import date, datetime

from .business import valid_id
from .catalog import TOOLS
from .contracts import AgentError, Outcome, Principal

_DRAFT = {"prepare_comment_draft", "prepare_danmaku_draft", "prepare_creator_interactions"}
_REPORT = {"create_video_report", "generate_feedback_report", "create_feedback_report"}
_KINDS = {"data", "analysis", "videoContent", "transcript", "feedback", "lookup"}
_MALFORMED = (AttributeError, KeyError, TypeError, ValueError)


def _require(ok, code="INVALID_EVIDENCE"):
    if not ok:
        raise AgentError(code)


def _reference(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,200}", value)


def _metrics(out, principal):
    from .query import _verified

    dates = []
    for receipt in out.evidence:
        data = receipt["data"]
        day = data["date"]
        _require(date.fromisoformat(day).isoformat() == day)
        _require(type(data["demo"]) is bool and data["demo"] is out.evidence[0]["data"]["demo"])
        _verified(data, out.meta["videoId"], day, data["demo"])
        dates.append(day)
    if len(dates) == 1:
        _require(out.meta.get("metricDate") == dates[0])
        _require(
            out.meta.get("metricOwner") and (not principal or out.meta["metricOwner"] == principal.owner)
        )
        if "query_video_metrics" not in out.tools:
            _require(_reference(out.meta["sourceRunId"]) and _reference(out.meta["sourceEvidenceId"]))
    else:
        _require(len(set(dates)) == len(dates) == 2 and out.meta.get("comparedDates") == sorted(dates))


def _window(request, vid):
    start, end = (datetime.fromisoformat(request[key]) for key in ("start", "end"))
    _require(str(request["videoId"]) == vid and start.tzinfo is end.tzinfo is None and start < end)


def _interval(facts):
    start, end = facts["startMs"], facts["endMs"]
    _require(type(start) is type(end) is int and 0 <= start < end)
    return start, end


def _video(facts, video):
    from .video.materials import valid_facts

    # Each clip stands on its own. Cached current-playback evidence can start
    # earlier than the requested window and overlap a newly sampled tail.
    start, end = _interval(facts)
    source = {"videoId": int(video["videoId"]), "sourceVersion": video["sourceVersion"]}
    _require(valid_facts(facts, source, start, end, facts["model"]))


def _transcript(facts, video, principal):
    ctx = facts["context"]
    start, end = _interval(ctx)
    _require(
        ctx["videoId"] == video["videoId"]
        and (not principal or ctx["tenantId"] == principal.tenant)
        and isinstance(ctx["sourceVersion"], str)
        and ctx["sourceVersion"].strip()
        and end <= ctx["durationMs"]
    )
    if "hasAudio" in video:
        from .video.bridge import demo_has_audio

        # Track availability is an owner-only source receipt. It can never
        # authenticate text fragments or substitute a public authorization epoch.
        _require(
            "identity" not in video
            and video["hasAudio"] is False
            and not demo_has_audio(video["videoId"])
            and ctx["domain"] == "owner"
            and ctx["sourceVersion"] == video["sourceVersion"]
            and re.fullmatch("[0-9a-f]{64}", ctx["sourceVersion"])
            and ctx["durationMs"] == video["durationMs"]
            and facts["kind"] == "transcript-availability-v1"
            and facts["status"] == "NO_AUDIO_TRACK"
            and facts["fragments"] == []
        )
    else:
        from .video.transcripts import CITATION_ID, MAX_EXCERPTS

        identity = video["identity"]
        asset = identity["asset"]
        _require(
            facts["kind"] == "audio-transcript-v1"
            and ctx["videoId"] == asset["videoId"]
            and ctx["tenantId"] == asset["tenantId"]
            and ctx["domain"] == asset["authorizationDomain"] == "public"
            and ctx["epoch"] == asset["revocationEpoch"]
            and ctx["sourceVersion"] == asset["sourceVersion"]
            and ctx["sourceVersion"] == video.get("sourceVersion", ctx["sourceVersion"])
            and ctx["durationMs"] == identity["durationMs"]
        )
        excerpts, status = facts["fragments"], facts["status"]
        _require(
            status in {"READY", "PARTIAL", "NOT_READY", "LIMITED", "NO_TEXT"}
            and isinstance(excerpts, list)
            and len(excerpts) <= MAX_EXCERPTS
            and bool(excerpts) == (status in {"READY", "PARTIAL"})
        )
        for fragment in excerpts:
            a, b = _interval(fragment)
            _require(
                start <= a < b <= end
                and CITATION_ID.fullmatch(fragment["citationId"])
                and fragment["precision"] in {"CLIP", "SEGMENT"}
                and isinstance(fragment["text"], str)
                and fragment["text"].strip()
            )
    # CURRENT records the anchor in context and reads the last minute only.
    _require(ctx["mode"] in {"CURRENT", "INTERVAL"})
    if ctx["mode"] == "CURRENT":
        _require(start == 0)
        start = max(0, end - 60_000)
        _require(all(f["endMs"] > start for f in facts["fragments"]))
    _require(end - start <= 300_000 and _interval(facts["requested"]) == (start, end))


def _feedback(facts, meta, run_id, draft):
    from .feedback.reading import RANKED, require_ranked

    request, vid = facts["request"], meta["videoId"]
    _window(request, vid)
    if facts.get("protocol") == RANKED or "read_coverage" in facts:
        require_ranked(facts)
    sources = request["sources"]
    _require(sources and len(set(sources)) == len(sources) and set(sources) <= {"COMMENT", "DANMAKU"})
    if draft:
        _require(str(facts["videoId"]) == vid and "jobId" not in facts)
    else:
        source = meta["feedbackRunId"]
        _require(_reference(source))
        if facts.get("historical"):
            _require(
                facts["historical"] is True
                and _reference(facts["source_evidence_id"])
                and facts["source_run_id"] == source == facts.get("jobId", source)
                and facts["source_evidence_id"] == meta["sourceEvidenceId"]
            )
        else:
            _require(facts["jobId"] == source and (not run_id or source == run_id))
    if "scope" in facts:
        scope = facts["scope"]
        _require(
            scope["video_id"] == vid
            and scope["timezone"] == "Asia/Shanghai"
            and scope["grounding"] in {"FEEDBACK_ONLY", "VIDEO_GROUNDED"}
            and all(scope[k] == request[k] for k in ("sources", "start", "end"))
        )
        _require(scope["grounding"] != "VIDEO_GROUNDED" or meta["videoEvidence"]["sourceVersion"])
    if "clip" in facts:
        clip = facts["clip"]
        start, end = _interval(clip)
        if details := clip["videoDetails"]:
            _require(
                str(details["videoId"]) == vid
                and _interval(details) == (start, end)
                and details["sourceVersion"] == meta["videoEvidence"]["sourceVersion"]
            )
        _require(all(start <= ref["playbackMs"] < end for ref in clip["references"]))


def _lookup(lookup, meta):
    page, vid = lookup["data"], meta["videoId"]
    _require(
        lookup["kind"] == "resource-lookup-v1"
        and lookup["operation"] == "read_report"
        and lookup["videoIds"] == [int(vid)]
        and page["historical"] is True
        and _reference(page["source_run_id"])
    )
    if "sourceVersion" in page:
        _require(
            str(page["request"]["videoId"]) == vid
            and _reference(page["source_evidence_id"])
            and _reference(page["artifact_id"])
            and page["sourceVersion"] == meta["videoEvidence"]["sourceVersion"]
        )
        _interval(page["request"])
        _require(page["url"] == f"/api/agent/runs/{page['source_run_id']}/reports/{page['artifact_id']}")
    elif "direct_text_matches" in page:
        # Search projections retain the run, but omit the source request.
        _require(page["source_run_id"] == meta["feedbackRunId"] and _reference(meta["sourceEvidenceId"]))
    else:
        _feedback(page, meta, None, False)


def _receipts(out, principal, run_id):
    from .query import dataset

    receipts = {}
    vid, video = out.meta.get("videoId"), out.meta.get("videoEvidence")
    draft = bool(_DRAFT.intersection(out.tools))
    _require(isinstance(out.evidence, list))
    _require(type(out.meta.get("readable", False)) is bool)
    if vid is not None or out.evidence:
        _require(valid_id(vid))
    if not out.evidence:
        _require(out.clarification or not set(out.tools) - {"read_skill", "read_history", "search_my_videos"})
        return receipts
    if video is not None:
        _require(video["videoId"] == vid)
        if "identity" not in video:
            _require(isinstance(video["sourceVersion"], str) and video["sourceVersion"].strip())
    for i, fact in enumerate(out.evidence, 1):
        # Implicit IDs must match Ledger.deliver, including collisions with explicit IDs.
        eid = fact.get("id", f"e{i}")
        _require(_reference(eid) and eid not in receipts)
        fields = fact.keys() - {"id"}
        _require(len(fields) == 1 and fields <= _KINDS)
        kind = fields.pop()
        facts = fact[kind]
        _require(isinstance(facts, dict))
        receipts[eid] = kind
        if kind == "analysis":
            _window(facts["query"], vid)
            _require(type(facts["demo"]) is bool)
            dataset(facts, facts["query"], facts["demo"])
        elif kind == "videoContent":
            _video(facts, video)
        elif kind == "transcript":
            from .video.chat import transcript_text

            _transcript(facts, video, principal)
            _require("read_video_transcript" in out.tools and out.text == transcript_text(facts))
        elif kind == "feedback":
            _feedback(facts, out.meta, run_id, draft)
        elif kind == "lookup":
            _lookup(facts, out.meta)
    kinds = set(receipts.values())
    if video is not None:
        _require(("identity" in video or "hasAudio" in video) == (kinds == {"transcript"}))
        if "hasAudio" in video:
            _require(out.meta["readable"] is False)
    if draft:
        _require(kinds in ({"videoContent"}, {"videoContent", "feedback"}) and len(receipts) == len(kinds))
    elif kinds == {"data"}:
        _metrics(out, principal)
    elif kinds != {"videoContent"}:
        _require(len(receipts) == 1)
    if out.meta.get("readable"):
        _require(
            not draft
            and (
                kinds <= {"videoContent", "transcript"}
                or (kinds == {"lookup"} and "sourceVersion" in out.evidence[0]["lookup"]["data"])
            )
        )
    return receipts


def _private(item, principal, run_id):
    from .ledger import fingerprint
    from .objects import LIMIT

    header = dict(item)
    ref = header.pop("_private")
    return (
        principal
        and run_id
        and "content" not in header
        and re.fullmatch("[a-f0-9]{32}", ref["key"])
        and re.fullmatch("[a-f0-9]{64}", ref["sha"])
        and type(ref["bytes"]) is int
        and 0 < ref["bytes"] <= LIMIT
        and ref["binding"] == fingerprint([principal.owner, run_id, header])
    )


def _artifacts(out, receipts, principal, run_id):
    # A current report has one producer and a local receipt. A historical
    # read links to its source run without republishing that run's artifact.
    reports = _REPORT.intersection(out.tools)
    feedback = next((fact["feedback"] for fact in out.evidence if "feedback" in fact), {})
    if feedback.get("status") == "NO_FEEDBACK":
        # A report tool can finish with only a receipt if all messages are
        # from the author or contain no useful feedback.
        _require(
            feedback["eligible"] == 0
            and out.artifacts == []
            and not {"artifactId", "url", "jsonUrl"} & feedback.keys()
            and "create_video_report" not in reports,
            "INVALID_ARTIFACT",
        )
        return
    _require(isinstance(out.artifacts, list) and len(out.artifacts) == len(reports) <= 1, "INVALID_ARTIFACT")
    if not out.artifacts:
        _require("artifactId" not in feedback, "INVALID_ARTIFACT")
        return
    item = out.artifacts[0]
    aid = item["id"]
    kind = "videoContent" if "create_video_report" in reports else "feedback"
    _require(
        re.fullmatch(r"rp_[a-zA-Z0-9_-]{1,128}", aid)
        and isinstance(item["name"], str)
        and item["name"].strip()
        and item["mediaType"] == "text/html"
        and receipts.get(item["evidenceId"]) == kind
        and (
            _private(item, principal, run_id)
            if "_private" in item
            else isinstance(item["content"], str) and item["content"].strip()
        ),
        "INVALID_ARTIFACT",
    )
    if kind == "feedback":
        url = f"/api/agent/runs/{feedback['jobId']}/reports/{aid}"
        _require(
            not feedback.get("historical")
            and feedback["artifactId"] == aid
            and feedback["url"] == url
            and feedback["jsonUrl"] == url + "/json",
            "INVALID_ARTIFACT",
        )


def validate(out: Outcome, *, principal: Principal | None = None, run_id: str | None = None) -> None:
    """Pure structural checks shared by the graph and the final ledger transaction."""
    if not isinstance(out, Outcome) or not isinstance(out.text, str) or not isinstance(out.meta, dict):
        raise AgentError("INVALID_ANSWER")
    if out.clarification is not None:
        if (
            not isinstance(out.clarification, str)
            or not out.clarification.strip()
            or out.text.strip()
            or out.evidence
            or out.artifacts
        ):
            raise AgentError("INVALID_ANSWER")
    elif not out.text.strip():
        raise AgentError("INVALID_ANSWER")
    if not isinstance(out.tools, list) or not all(
        isinstance(name, str) and name in TOOLS for name in out.tools
    ):
        raise AgentError("TOOL_NOT_AVAILABLE")
    if "compound" in out.meta:
        from .compound_delivery import split

        for part in split(out):
            validate(part, principal=principal, run_id=run_id)
        return
    try:
        receipts = _receipts(out, principal, run_id)
    except _MALFORMED as exc:
        raise AgentError("INVALID_EVIDENCE") from exc
    try:
        if not out.clarification:
            _artifacts(out, receipts, principal, run_id)
    except _MALFORMED as exc:
        raise AgentError("INVALID_ARTIFACT") from exc


async def validate_draft(tx, p, rid, row):
    """Verify the transaction's preview against *this* run's assembled receipts."""
    if not _DRAFT.intersection(row["tools"]):
        return
    from .interaction import _DRAFTS, _TOOLS, _verify

    draft = await tx.get(p.owner, _DRAFTS, rid)
    try:
        _require(
            draft
            and draft["state"] == "DRAFT"
            and draft["confirmed"] is None
            and (draft["runId"], draft["tenantId"], draft["userId"]) == (rid, p.tenant, p.user)
            and (_TOOLS[draft["kind"]] in row["tools"] or "prepare_creator_interactions" in row["tools"]),
            "INVALID_DRAFT",
        )
        _verify(draft, row, demo=None)
    except _MALFORMED as exc:
        raise AgentError("INVALID_DRAFT") from exc
