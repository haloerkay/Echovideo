"""Bind receipts to the host's selection before they can enter a replayable checkpoint.

Delivery validates the result itself. These checks also need the original request,
which intentionally does not travel with the model or the saved outcome.
"""

from .contracts import AgentError, Outcome
from .targets import VideoAccess


def require(ok):
    if not ok:
        raise AgentError("INVALID_EVIDENCE")


def metrics(out: Outcome, vid: str, dates: tuple[str, ...], window: tuple[str, str] | None, demo: bool):
    require(out.meta.get("videoId") == vid and not out.meta.get("readable"))
    if window:
        require(len(out.evidence) == 1)
        fact = out.evidence[0].get("analysis", {})
        require(fact.get("demo") is demo)
        require(fact.get("query") == {"videoId": int(vid), "start": window[0], "end": window[1]})
        return
    rows = [item.get("data", {}) for item in out.evidence]
    require(bool(dates) and sorted(row.get("date", "") for row in rows) == sorted(dates))
    require(all(row.get("videoId") == int(vid) and row.get("demo") is demo for row in rows))


def clip(facts, vid, version, start, end):
    require(isinstance(facts, dict))
    require(facts.get("videoId") == int(vid))
    if version is not None:
        require(facts.get("sourceVersion") == version)
    if start is not None:
        require((facts.get("startMs"), facts.get("endMs")) == (start, end))
    else:
        require(facts.get("startMs") == 0)


def verified_clip(svc, facts, vid, version, start, end):
    """Validate the entire receipt before it may seed another call or a durable preview."""
    from .video.bridge import video
    from .video.materials import valid_facts

    clip(facts, vid, version, start, end)
    source = {"videoId": int(vid), "sourceVersion": version}
    require(valid_facts(facts, source, start, end, video(svc).model))
    require(
        bool(facts["summary"].strip())
        and facts.get("coverage") in {"SAMPLED_FRAMES", "SAMPLED_FRAMES_AND_AUDIO_TRANSCRIPT"}
    )


def coverage(parts, vid, version, start, end):
    """Current playback may reuse a longer watched clip and append an overlapping tail."""
    require(1 <= len(parts) <= 2)
    cursor = start
    for item in parts:
        require(item.get("videoId") == int(vid) and item.get("sourceVersion") == version)
        require(max(0, end - 90_000) <= item["startMs"] <= cursor < item["endMs"] <= end)
        cursor = item["endMs"]
    require(cursor == end)


def planned(plan, task, out: Outcome, *, demo: bool):
    """Use the planner's original conditions, separate from mutable tool-session state."""
    if out.clarification or not plan.vid:
        return
    vid, kind, cond = plan.vid, plan.kind, plan.conditions
    expected = VideoAccess.for_kind(vid, kind)
    if kind == "transcript" and plan.autonomous:
        require(plan.transcript_origin and out.meta.get("videoEvidence") == plan.transcript_origin)
        if plan.transcript_origin.get("hasAudio") is False:
            require(demo)
            expected = VideoAccess(vid)
    require(VideoAccess.from_metadata(out.meta) == expected)
    if kind in {"metric", "overview"}:
        span = (cond["start"], cond["end"]) if kind == "overview" else None
        metrics(out, vid, tuple(cond.get("dates", ())), span, demo)
    elif kind in {"video", "draft"}:
        require(bool(out.evidence))
        version = plan.source_version or task.context.get("sourceVersion")
        clip(out.evidence[0].get("videoContent", {}), vid, version, cond.get("start_ms"), cond.get("end_ms"))
        if kind == "video":
            require(bool(out.artifacts) == cond["report"])
        else:
            feedback = [row["feedback"].get("request") for row in out.evidence if "feedback" in row]
            require(feedback == ([cond["feedback_request"]] if cond["feedback"] else []))
    elif kind == "feedback":
        require(len(out.evidence) == 1)
        require(out.evidence[0].get("feedback", {}).get("request") == cond["request"])
    elif kind == "report":
        require(len(out.evidence) == 1)
        page = out.evidence[0].get("lookup", {}).get("data", {})
        require((page.get("source_run_id"), page.get("artifact_id")) == (cond["run_id"], cond["artifact_id"]))
        if plan.autonomous:
            require(page.get("source_evidence_id") == plan.source_evidence)
            if plan.detail:
                from .history_detail import render

                if plan.detail.tool == "search_feedback":
                    require("_presentation" not in page)
                    plan.detail.verify({**page, "_presentation": out.text})
                else:
                    plan.detail.verify(page)
                    require(out.text == render(page))
    elif kind == "transcript":
        require(len(out.evidence) == 1)
        context = out.evidence[0].get("transcript", {}).get("context", {})
        require(context.get("sourceVersion") == (plan.source_version or task.context.get("sourceVersion")))
        require(context.get("mode") == ("CURRENT" if "anchor_ms" in cond else "INTERVAL"))
        require(context.get("startMs") == cond.get("start_ms", 0))
        require(context.get("endMs") == cond.get("end_ms", cond.get("anchor_ms")))
