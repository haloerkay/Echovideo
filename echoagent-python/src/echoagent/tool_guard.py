"""Admit a complete tool batch from one run's grants, conditions and receipts."""

import re

from . import catalog, guided, history, native_dialog
from .contracts import AgentError


def ensure(ok):
    if not ok:
        raise AgentError("TASK_CONSTRAINT_VIOLATION")


def admit(session, proposals):
    """Never execute or update a receipt until every proposal is accepted."""
    plan = session.plan
    batch = catalog.validate(proposals, session.active, skills=plan.skills, permitted=plan.tools)
    if session.guided:
        _check_step(guided.next_step(session), batch)
    days = set(session.metrics)
    for _, name, args in batch:
        if (name, args) in session.completed:
            raise AgentError("NO_PROGRESS")
        if "video_id" in args:
            ensure(str(args["video_id"]) == session.vid)
        if name == "query_video_metrics":
            ensure(args["metric"] == session.scope["metric"])
            ensure(args["date"] in session.scope["dates"] and args["date"] not in days)
            days.add(args["date"])
        elif name == "query_danmaku":
            ensure(args == session.scope)
        elif name == "search_my_videos" and plan.autonomous:
            ensure(plan.kind == "catalog" and not session.listings and args == session.scope)
        elif name == "analyze_video_content":
            ensure(not session.vision and args == catalog.video_arguments(session.scope))
        elif name == "create_video_report":
            ensure(session.vision and args["evidence_id"] == session.vision)
        elif name == "read_history":
            ensure(args.get("query", "") == session.scope["query"])
        elif name == "read_report":
            ensure(all(args.get(key) == value for key, value in session.scope.items()))
        elif name in {"read_result", "search_feedback"}:
            if name == "search_feedback" and plan.kind == "report":
                ensure(len(batch) == 1)
            _check_reference(session, name, args)
        elif name == "ask_clarification":
            native_dialog.verify_text(args["question"])
        elif name in {"read_skill", "search_my_videos", "read_video_transcript"}:
            # No additional host bindings. Transcript bounds come from the plan.
            continue
        elif plan.kind == "draft":
            _check_draft(session, name, args)
        elif session.feedback:
            session.feedback.check(name, args, session.vision)
        else:
            raise AgentError("TOOL_NOT_AVAILABLE")
    return batch


def _check_step(step, batch):
    """Guidance adds ordering and exact fields. All evidence checks are shared."""
    if step is None:
        raise AgentError("NO_PROGRESS")
    if len(batch) != 1:
        raise AgentError("INVALID_TOOL_CALL")
    _, name, args = batch[0]
    if name == "ask_clarification":
        return
    if name != step.name:
        raise AgentError("TOOL_NOT_AVAILABLE")
    ensure(not args.keys() - step.args.keys() - set(step.fields))
    ensure(all(args.get(key) == value for key, value in step.args.items()))


def _check_draft(session, name, args):
    scope = session.scope
    ensure(session.vision)
    if name == "analyze_feedback":
        ensure(scope["feedback"] and not session.audience and "analysis_id" not in args)
        ensure(args.get("video_evidence_id", session.vision) == session.vision)
        return
    ensure(name in {"prepare_comment_draft", "prepare_danmaku_draft", "prepare_creator_interactions"})
    ensure(args.get("kind", scope["kind"]) == scope["kind"])
    ensure(args["video_evidence_id"] == session.vision)
    ensure(bool(session.audience) == scope["feedback"])
    ensure(args.get("feedback_evidence_id") == session.audience)
    ensure(not catalog.argument_issue(session.draft_items(), args["items"]))


def _check_reference(session, name, args):
    ensure(args["result_id"] in session.facts)
    if session.plan.kind != "report":
        ensure(not {"topic_id", "original_id", "section"} & args.keys())
        return
    ensure(args["result_id"] == session.report)
    if detail := getattr(session.plan, "detail", None):
        detail.verify(session.facts[session.report], summary=True)
        ensure(name == detail.tool and args == dict(result_id=session.report, **dict(detail.arguments)))
        return
    message = session.task.message
    if name == "search_feedback":
        ensure(args["query"].casefold() in message.casefold())
        quoted = re.findall(r'[“「"]([^”」"]+)[”」"]', message)
        if quoted:
            ensure(len(quoted) == 1 and args["query"] == quoted[0])
        return
    # A selector on a section that ignores it would silently return a different page.
    section = args.get("section", "summary")
    ensure(("original_id" in args) == (section == "original_text"))
    if section in {"original_text", "originals", "children"}:
        ensure("topic_id" in args)
    if "topic_id" in args:
        ensure(section != "summary")
        if topic := history._TOPIC.search(message):
            ensure(args["topic_id"] == topic[0].upper())
    if "original_id" in args and (original := history._ORIGINAL.search(message)):
        ensure(args["original_id"] == original[0].upper())
    if order := history._ORDINAL.search(message):
        position = int(native_dialog._NUMBERS.get(order[1], order[1]))
        ensure(
            args.get("section") == "topics"
            and args.get("offset", 0) == position - 1
            and args.get("limit") == 1
            and "topic_id" not in args
        )
