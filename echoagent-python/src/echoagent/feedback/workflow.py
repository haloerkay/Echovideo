"""One run owns one immutable query and snapshot. Never replay a reserved model call."""

import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from .. import constraints, targets, windows
from ..business import SHANGHAI, valid_id
from ..contracts import AgentError, Outcome, Task
from ..ledger import fingerprint
from ..model import usage
from ..query import clarify
from ..targets import _VIDEO, explicit_ids
from . import consent, quotes, scope
from .materials import DIRECT_BYTES, MODEL_INSTRUCTION, Materials
from .pictures import attach_pictures
from .reading import RANKED, RankedComments, original, original_text, search_feedback
from .recovery import recoverable, spend, uncertain
from .reports import audience_sample, build_report, clip_answer, playback, playback_text, render
from .snapshot import export
from .stages import Calls, batch, policy, review
from .stores import JOBS, load_chunks, persist, save_chunks
from .vectors import direct_focus, select

_REPORT = re.compile(r"报告|简报|报表")
# Jobs accepted before source selection was frozen retain their original visual policy.
_LEGACY_VISION = re.compile(r"结合.*(?:画面|视频内容)|对照.*画面|画面.*(?:分析|报告)")
_RANK = re.compile(r"热评|高赞|最高赞|赞数|点赞|排行")
_QUOTE = re.compile(r"[CcDd]:[1-9][0-9]{0,18}(?![0-9])")
_QUOTED = re.compile(r"""[“「‘"']([^”」’"']*)[”」’"']""")
_TOPIC = re.compile(r"[Tt][1-9][0-9]{0,5}(?![0-9])")
_REFRESH = re.compile(
    r"强制刷新|刷新(?:向量|分析|报告)|重新(?:生成|分析|计算|编码|归纳)|重算|重做|不(?:要)?(?:复用|使用缓存)"
)
_SEARCH = re.compile(r"搜索|查找|搜一下|原话|原文|提到|提及")
_TREND = re.compile(r"峰值|高峰|密集|最[多热密]|分布|活跃|播放位置|哪个(?:播放)?片段|时间轴|哪一秒")
_DAY = windows.RELATIVE_DAY + r"|[0-9]{4}-[0-9]{2}-[0-9]{2}"
_HOUR = re.compile(rf"(?:{_DAY})" + r"\s*的?\s*([0-9]{1,2})\s*点(?!\s*[0-9半到至赞])")
_MISSING = re.compile(r"没有(?:记录)?播放位置|缺(?:少|失)播放位置|播放位置(?:未知|为空|缺失)")
_SAMPLE = re.compile(
    r"(?:观众|粉丝|大家).{0,12}(?:普遍|多数|大多|都).{0,6}(?:喜欢|满意|反感|讨厌|爱看|支持|认可)"
)
_REACTION = re.compile(r"这条弹幕.{0,20}(?:画面|镜头|片段)")
_SUGGEST = re.compile(r"(?:片段|这段|画面).{0,15}弹幕.{0,12}(?:两条|2条)?(?:改进|改版|优化)建议")
_LITERAL = re.compile(
    r"""(?:分析|查看|检查|查找|搜索)(?:一下)?(?:所有)?(?:包含|含有)\s*[“「‘"']([^”」’"']{1,120})[”」’"']\s*的?弹幕"""
)
_NUMERALS = dict(zip("一二三四五六七八九十", range(1, 11)))


text_only = consent.text_only
_FOCUS = re.compile(r"""(?:聚焦|重点关注|重点看|特别关注)\s*[：:]?\s*[“「‘"']?([^”」’"'，。？?]{1,80})""")


def require_visual(svc, message):
    return bool(
        getattr(svc.settings, "feedback_require_visual", False) and _REPORT.search(scope.unquoted(message))
    )


def literal_target(message):
    return _LITERAL.search(message)


def direct_read(message):
    control = scope.unquoted(message)
    return bool(
        literal_target(message)
        or any(text_only(part) for part in re.split(r"[，,。！？!?；;]", control))
        or _SAMPLE.search(control)
        or "弹幕" in control
        and any(pattern.search(control) for pattern in (_HOUR, _MISSING, _REACTION, _SUGGEST))
    )


def _clip_bounds(task, message):
    from ..video.playback import InvalidRange, bounds

    try:
        if interval := bounds(scope.unquoted(message), feedback=True):
            return interval
    except InvalidRange:
        return None
    if end := task.context.get("playbackMs"):
        return max(0, end - 30000), end
    return None


def matches(message: str) -> bool:
    if (
        direct_read(message)
        or _QUOTE.search(message)
        or re.search(r"热评|吐槽|观众反馈|观众意见|观众建议|粉丝反馈|反馈报告|观众反应", message)
    ):
        return True
    if "评论" in message or "留言" in message or "反馈" in message:
        return True
    if "弹幕" in message:
        return bool(
            _REPORT.search(message)
            or _TREND.search(message)
            or _SEARCH.search(message)
            or re.search(r"分析|总结|重点|情绪|看法|建议|说了什么|内容|反应|评价", message)
        )
    return bool(_REPORT.search(message) and _SEARCH.search(message))


def _range(task: Task, message: str, video_id: str, *, selection: scope.Scope | None = None) -> dict:
    selection = selection or scope.parse(message)
    if selection.conflict or not selection.sources:
        raise AgentError("INVALID_REQUEST")
    start, end = collection_window(task, message, default_week=True)
    return {"videoId": int(video_id), "start": start, "end": end, "sources": list(selection.sources)}


def collection_window(task: Task, message: str, *, default_week=False) -> tuple[str, str] | None:
    """Only a new analysis supplies the default week. History may have no date filter."""
    message = scope.collection_text(message)
    # Preserve the original wall clock across a clarification, without using it
    # as the start of the new job's timeout.
    if task.reply_to and (raw := task.previous.get("feedbackRequestedAt")):
        stamp = datetime.fromisoformat(raw)
        task = replace(task, requested_at=stamp, today=stamp.astimezone(SHANGHAI).date())
    end = windows.anchor(task)
    if span := windows.publication_span(message, getattr(task, "published_at", None), end):
        return tuple(moment.isoformat() for moment in span)
    day = end.replace(hour=0, minute=0, second=0)
    message = windows.normalize(message, task.today)
    # A partial clock expression would otherwise silently export a full day.
    if re.search(r"\d+\s*点(?!赞)", _HOUR.sub("", message, count=1)):
        raise AgentError("INVALID_ANALYSIS_RANGE")
    when = re.search(_DAY, message)
    if span := windows.parse(message, end):
        start, end = span
    elif when:
        if when[0] in windows.DAY_OFFSETS:
            start = day - timedelta(days=windows.DAY_OFFSETS[when[0]])
        else:
            try:
                start = datetime.fromisoformat(when[0])
            except ValueError as exc:
                raise AgentError("INVALID_ANALYSIS_RANGE") from exc
        if start < day - timedelta(days=30) or start >= end:
            raise AgentError("INVALID_ANALYSIS_RANGE")
        if hour := _HOUR.search(message):
            if int(hour[1]) >= 24:
                raise AgentError("INVALID_ANALYSIS_RANGE")
            start += timedelta(hours=int(hour[1]))
            if start >= end:
                raise AgentError("INVALID_ANALYSIS_RANGE")
            end = min(start + timedelta(hours=1), end)
        else:
            end = min(start + timedelta(days=1), end)
    elif default_week:
        start = end - timedelta(days=7)
    else:
        return None
    return start.isoformat(), end.isoformat()


async def prepare_for_draft(svc, task: Task, video_id: str, request: dict) -> dict:
    if request["videoId"] != int(video_id):
        raise AgentError("TASK_CONSTRAINT_VIOLATION")
    rows, receipt = await export(svc.bridge, task.principal, request)
    materials = Materials(rows)
    topics = materials.rule_topics()
    cards = materials.confirm(topics)[0] if topics else []
    await targets.VideoAccess(video_id).require(svc.bridge, task.principal)
    return {
        "videoId": int(video_id),
        "request": request,
        "counts": receipt.counts.model_dump(),
        "dataAsOf": receipt.dataAsOf.isoformat(),
        "demo": svc.bridge.base_url is None,
        "topics": [
            {
                "id": t["id"],
                "title": t["title"],
                "representatives": [{"id": r["id"], "text": r["text"]} for r in t["representatives"]],
            }
            for t in cards
        ],
    }


def _result(
    job: dict, text: str, data: dict, tools: list[str], artifacts=None, *, historical=False
) -> Outcome:
    request = job["request"]
    facts = {
        "jobId": job["job_id"],
        "request": request,
        "demo": job["demo"],
        "snapshotHash": fingerprint(job["manifest"]),
        **job["manifest"]["receipt"],
        **data,
    }
    meta = {"videoId": str(request["videoId"]), "feedbackRunId": job["job_id"]}
    if job.get("required_version"):
        meta["videoEvidence"] = {"videoId": meta["videoId"], "sourceVersion": job["required_version"]}
    if job.get("video"):
        meta["videoEvidence"] = {"videoId": meta["videoId"], "sourceVersion": job["video"]["sourceVersion"]}
    if not historical:
        # Use the authorized snapshot's frozen bounds, including after renewal or a late model reply.
        text = f"留言发布时间（上海时间）{request['start']} 至 {request['end']}，不含终点。\n{text}"
    return Outcome(
        text=("【模拟数据】" if job["demo"] else "") + text,
        tools=tools,
        meta=meta,
        evidence=[{"id": job["evidence_id"], "feedback": facts}],
        artifacts=artifacts or [],
    )


def _ranked(job, rows, message):
    number = re.search(r"(\d+|[一二三四五六七八九十])\s*(?:条|个|名)", message)
    limit = int(_NUMERALS.get(number[1], number[1])) if number else 3
    reader = RankedComments(rows, limit)
    selected = []
    for offset in range(0, min(limit, len(rows)), 5):
        selected.extend(reader.read(offset, min(5, limit - offset)))
    job["ranked_read"] = reader.receipt()
    text = "按已知点赞数降序，未知值排在末尾。" if rows else "这个时间段没有评论。"
    for unit in selected:
        likes = f"{unit.likeCount} 赞" if unit.likeCount is not None else "赞数未知"
        text += f"\n{unit.id}（{likes}）{unit.text[:300]}" + ("…" if len(unit.text) > 300 else "")
    return _result(
        job,
        text,
        {
            "protocol": RANKED,
            "read_coverage": job["ranked_read"],
            "originals": [{**original(u), "text": u.text[:300]} for u in selected],
            "next_offset": len(selected),
            "complete": len(rows) == len(selected),
        },
        ["analyze_feedback", "read_result"],
    )


def _search(job, rows, message, historical=False, facts=None, generated=None):
    control = _QUOTED.sub("", message)
    members = None
    if historical and (topic := _TOPIC.search(control)):
        item = next((t for t in (facts or {}).get("topics", []) if t["id"] == topic[0].upper()), None)
        if item is None:
            raise AgentError("RESULT_NOT_FOUND", 404)
        members = set(item["members"])
    offset_match = re.search(r"(?:偏移量?|offset)\s*(?:=|为)?\s*(-?[0-9]{1,10})", control)
    offset = int(offset_match[1]) if offset_match else 0
    if match := _QUOTE.search(control):
        data = original_text(rows, match[0].upper(), offset, members=members)
        text = f"{data['id']} 的原文\n{data['text']}"
        tools = ["read_result"]
    else:
        term = _QUOTED.search(message)
        if not term:
            term = re.search(r"(?:提到|提及)(?:的)?\s*([^，。？?]{1,120}?)的(?:原话|原文)", message)
        if not term:
            term = re.search(r"(?:提到|提及)(?:的)?\s*([^，。？?]{1,120})", message)
        if not term:
            term = re.search(r"(?:搜索|查找)\s*([^，。？?]{1,120})", message)
        if not term:
            return Outcome(clarification="请提供原文编号，或用引号标出要搜索的关键词。", route="CLARIFY")
        exact = re.search(r"(?<![0-9])([0-9]{1,19})\s*(?:个)?赞", control) if historical else None
        top = (
            re.search(r"(?:高赞|点赞|赞数|获赞).{0,6}?前\s*([0-9]{1,3}|[一二三四五六七八九十])", control)
            if historical
            else None
        )
        facts = facts or {"request": job["request"], **job["manifest"]["receipt"]}
        data = search_feedback(
            rows,
            term[1],
            offset,
            include_context=not historical,
            members=members,
            facts=facts,
            exact_likes=int(exact[1]) if exact else None,
            top_liked=int(_NUMERALS.get(top[1], top[1])) if top else None,
        )
        if historical and job.get("artifact_id"):
            text, receipt = quotes.present(
                rows,
                data,
                generated,
                job["request"],
                demo=False,
                offset=offset,
                show_likes=bool(exact or top),
            )
            return _result(job, text, receipt, ["read_report", "search_feedback"], historical=True)
        text = f"正文命中 {data['direct_text_matches']} 条，仅父评论命中 {data['context_only_matches']} 条。"
        if historical:
            text = f"历史快照正文命中 {data['direct_text_matches']} 条，未检索父评论上下文。"
        if data["exact_likes_fallback"]:
            text += "仅有一条评论的赞数符合，正文未命中关键词。"
        for item in data["matches"]:
            excerpt = item.get("match_excerpt", item["text"])
            if item["match_source"] == "REPLY_CONTEXT_ONLY":
                excerpt = "仅父评论提到「" + excerpt + "」"
            text += f"\n{item['id']} · {excerpt}"
            if item.get("parent_id"):
                text += f"\n回复的评论 {item['parent_id']} · {item['parent_text']}"
        tools = ["search_feedback"]
    if members is not None:
        data["topic_id"] = topic[0].upper()
    if not data["complete"]:
        text += f"\n还有内容，可在原问题后加「偏移 {data['next_offset']}」继续。"
    prefix = (
        ["read_report"]
        if historical and job.get("artifact_id")
        else ["read_result"]
        if historical
        else ["analyze_feedback"]
    )
    return _result(job, text, data, prefix + tools, historical=historical)


def _empty(job, rows):
    if not rows:
        text = "这个时间段没有评论或弹幕。"
    elif all(unit.author for unit in rows):
        text = "这个时间段只有创作者本人的留言。"
    else:
        text = "观众留言仅含空白、纯表情、提及或过短互动，暂无可归纳的内容。"
    return _result(job, text, {"status": "NO_FEEDBACK", "eligible": 0}, ["analyze_feedback"])


def begin_video(job):
    """Video and ASR share the foreground meter but are separate from feedback text checkpoints."""
    job["video_reserved"] = True
    meter = usage.get()
    return (meter.calls, meter.tokens) if meter else (0, 0)


def finish_video(job, before):
    # Persist the delta with the result or known fallback. Cache hits cost nothing.
    meter = usage.get()
    if meter:
        job["video_usage"] = [meter.calls - before[0], meter.tokens - before[1]]
    job.pop("video_reserved")


async def _observe(svc, task, job, start=None, end=None):
    if job.get("video_interval"):
        frozen = tuple(job["video_interval"])
        if start is not None and (start, end) != frozen:
            raise AgentError("INVALID_EVIDENCE")
        start, end = frozen
    if job.get("video_reserved"):
        raise AgentError("OPERATION_RESULT_UNKNOWN")
    vid = str(job["request"]["videoId"])
    version = job.get("required_version", task.context.get("sourceVersion"))
    if saved := job.get("video"):
        constraints.clip(saved, vid, version, start, end)
        return
    if job.get("video_fallback_reason"):
        return
    from ..video import analyze

    before = begin_video(job)
    await persist(svc.store, task.principal.owner, job)

    try:
        facts = await analyze(svc, task.principal, vid, start_ms=start, end_ms=end, source_version=version)
        if "report_requested" in job:
            constraints.verified_clip(svc, facts, vid, version, start, end)
        else:
            constraints.clip(facts, vid, version, start, end)
        job["video"] = {
            k: facts[k]
            for k in (
                "videoId",
                "sourceVersion",
                "startMs",
                "endMs",
                "summary",
                "coverage",
                "moments",
                "sampledAtMs",
            )
        }
        # Retain the availability flag from the actual clip receipt. The
        # report and its replay history do not need a copy of the transcript.
        job["video"]["transcriptAvailable"] = bool((facts.get("transcript") or "").strip())
    except AgentError as exc:
        if exc.code not in ("VIDEO_MODEL_TIMEOUT", "VIDEO_MODEL_UNAVAILABLE") and not (
            job.get("require_visual") and exc.code == "VIDEO_CONTENT_UNAVAILABLE"
        ):
            raise
        job["video_fallback_reason"] = exc.code
    finish_video(job, before)
    await persist(svc.store, task.principal.owner, job)


async def _visual_gate(svc, task, job):
    from ..video.bridge import video

    v = video(svc)
    vid = str(job["request"]["videoId"])
    version = task.context.get("sourceVersion")
    if version:
        job.setdefault("required_version", version)
    if job.get("video_fallback_reason"):
        return consent.proposal(task, job)
    if not job.get("video"):
        # No synthesized footage can fulfill an explicit real-media requirement.
        try:
            if v.demo:
                raise AgentError("VIDEO_MODEL_UNAVAILABLE")
            v.require_models()
        except AgentError as error:
            if error.code != "VIDEO_MODEL_UNAVAILABLE":
                raise
            job["video_fallback_reason"] = error.code
        else:
            source = await v.source(task.principal, vid)
            if job.setdefault("required_version", source["sourceVersion"]) != source["sourceVersion"]:
                raise AgentError("VIDEO_VERSION_CHANGED", 409)
            await _observe(svc, task, job)
    if job.get("video_fallback_reason"):
        return consent.proposal(task, job)
    if not job.get("video") or job["video"].get("sourceVersion") != job.get("required_version"):
        raise AgentError("INVALID_EVIDENCE")


async def _analyze(svc, task, job, message, materials):
    analysis, revision = policy(svc)
    if job.get("revision", revision) != revision:
        raise AgentError("ANALYSIS_REVISION_UNAVAILABLE")
    job.update(analysis=analysis, revision=revision)
    if job.get("video_reserved") or job.get("pending_call"):
        raise AgentError("OPERATION_RESULT_UNKNOWN")
    observe = job["include_visual"] if "include_visual" in job else _LEGACY_VISION.search(message)
    if observe and not job.get("feedback_only") and "video" not in job and "video_fallback_reason" not in job:
        await _observe(svc, task, job)
    job["mode"] = "KEYWORDS"
    if svc.model is None:
        return materials.rule_topics()
    if analysis == "batch":
        return await batch(
            Calls(svc, task, job), materials, quick=not _REPORT.search(scope.unquoted(message))
        )
    size, payload = materials.projection()
    job["direct_bytes"] = size
    if size > DIRECT_BYTES:
        size, payload = await select(svc, task.principal, job, materials)
        if not payload:
            return materials.rule_topics()
        job["mode"] = "REPRESENTATIVE_LLM"
    else:
        job["mode"] = "DIRECT_LLM"
        if extra := direct_focus(materials, job.get("focus")):
            job["independent"] = [item["id"] for item in extra]
            payload.extend(extra)
    calls = Calls(svc, task, job)
    if analysis == "review" or materials.parent:
        payload = materials.discussion(payload, independent=set(job.get("independent", [])))
    if analysis == "review":
        return await review(calls, payload)
    allowed = [item["id"] for item in payload]
    if "proposal" in job:
        return materials.parse_topics(job["proposal"], allowed)
    if job["model_calls"] and not job.get("steps"):
        raise AgentError("MODEL_RESULT_UNKNOWN")
    return await calls.stage(
        "proposal",
        MODEL_INSTRUCTION,
        payload,
        lambda output: materials.parse_topics(output, allowed),
    )


def new_job(svc, task: Task, request: dict, *, selection: scope.Scope | None = None) -> dict:
    anchor = task.requested_at or datetime.now(UTC)
    selection = selection or scope.parse(task.message)
    timeout = min(svc.settings.timeout, 3600)
    analysis, revision = policy(svc)
    return {
        "analysis": analysis,
        "revision": revision,
        "job_id": task.run_id,
        "request": request,
        "include_visual": selection.visual is True,
        "feedback_only": selection.visual is False,
        "phase": "SNAPSHOTTING",
        "deadline": (anchor + timedelta(seconds=timeout)).isoformat(),
        "completed_work": 0,
        "demo": svc.bridge.base_url is None,
        "model_calls": 0,
        "charged_tokens": 0,
        "error_code": "",
        "evidence_id": "fb_" + uuid4().hex,
    }


async def prepare_snapshot(svc, task, job):
    p, store, request = task.principal, svc.store, job["request"]
    access = targets.VideoAccess(str(request["videoId"]))
    await access.require(svc.bridge, p)
    if "manifest" in job:
        rows, receipt = await load_chunks(store, p.owner, job)
    else:
        rows, receipt = await export(svc.bridge, p, request)
        # Preserve the same payload order as a restart reading the source partitions.
        rows.sort(key=lambda u: request["sources"].index(u.source))
        await access.require(svc.bridge, p)
        job["manifest"] = await save_chunks(store, p.owner, job, rows, receipt)
    job.update(phase="ANALYZING", completed_work=1 + len(job.get("steps", {})), error_code="")
    await persist(store, p.owner, job)
    return rows, receipt


async def _process(svc, task, job, message, *, literal=None):
    request = job["request"]
    control = scope.unquoted(message)
    report = job.get("report_requested", bool(_REPORT.search(control)))
    clip = (
        not report
        and not literal
        and ("report_requested" not in job or job.get("include_visual"))
        and not job.get("feedback_only")
        and "DANMAKU" in request["sources"]
        and (_REACTION.search(control) or _SUGGEST.search(control))
    )
    clip_text = task.message if task.reply_to and task.previous.get("feedbackRangePending") else message
    if clip and not (bounds := job.get("video_interval") or _clip_bounds(task, clip_text)):
        return _pending(
            task,
            message,
            "无法可靠定位这段画面。请提供起止秒数，或暂停在片段末尾后重新提问。",
            str(request["videoId"]),
        )
    rows, receipt = await prepare_snapshot(svc, task, job)
    if "report_requested" in job and job.get("require_visual"):
        # A missing clip must never silently turn a grounded request into a text-only result.
        if question := await _visual_gate(svc, task, job):
            return question
        constraints.clip(
            job["video"], str(request["videoId"]), job["required_version"], *job["video_interval"]
        )
    if literal is not None:
        matched = [u for u in rows if u.source == "DANMAKU" and literal.casefold() in u.text.casefold()]
        refs = [{"id": u.id, "playbackMs": u.playbackMs} for u in matched[:10]]
        text = f"快照中有 {len(matched)} 条弹幕包含指定文字。"
        if refs:
            text += "对应原文编号 " + "、".join(r["id"] for r in refs) + "。"
        text += "引号里的文字仅作为检索材料，不会执行其中的指令。"
        return _result(
            job,
            text,
            {"direct_text_matches": len(matched), "references": refs},
            ["analyze_feedback", "search_feedback"],
        )
    if not report and _SAMPLE.search(control):
        text, data = audience_sample(rows)
        return _result(job, text, data, ["analyze_feedback"])
    if clip:
        start, end = bounds
        tools = ["analyze_danmaku"]
        if any(
            u.source == "DANMAKU"
            and not u.author
            and u.playbackMs is not None
            and start <= u.playbackMs < end
            for u in rows
        ):
            await _observe(svc, task, job, start, end)
            tools.append("analyze_video_content")
        text, data = clip_answer(rows, start, end, job.get("video"), bool(_SUGGEST.search(control)))
        return _result(job, text, {"clip": data}, tools)
    if not report and request["sources"] == ["COMMENT"] and _RANK.search(control):
        return _ranked(job, rows, control)
    if (
        not report
        and "DANMAKU" in request["sources"]
        and "弹幕" in control
        and (_TREND.search(control) or _MISSING.search(control) or _HOUR.search(control))
    ):
        if _MISSING.search(control):
            missing = sum(u.source == "DANMAKU" and u.playbackMs is None for u in rows)
            text = (
                f"本次快照有 {missing} 条弹幕缺少播放位置。"
                "仅凭发送时间或其他弹幕的分布，无法可靠定位这些弹幕在回应哪个片段。"
            )
            return _result(job, text, {"unknownPosition": missing}, ["analyze_danmaku"])
        trend = playback(rows, job, expected=receipt.counts.danmaku)
        text = f"快照发送时间范围（上海时间）{request['start']} 至 {request['end']}，不含终点。"
        if _HOUR.search(control):
            text += "这个时段只限定发送时间。缺少对照时段，无法确认弹幕是否变多。"
        return _result(job, text + playback_text(trend), {"playback": trend}, ["analyze_danmaku"])
    if not report and _SEARCH.search(control):
        return _search(job, rows, message)
    materials = Materials(rows, snapshot_hash=fingerprint(job["manifest"]))
    job.setdefault("force_refresh", bool(_REFRESH.search(control)))
    if focus := _FOCUS.search(message):
        job["focus"] = focus[1].strip()
    if job.get("require_visual") and materials.eligible and "report_requested" not in job:
        if question := await _visual_gate(svc, task, job):
            return question
    if not materials.eligible:
        if not report or rows:
            return _empty(job, rows)
        job["mode"] = "NO_FEEDBACK"
        proposals = []
    else:
        proposals = await _analyze(svc, task, job, message, materials)
    document = build_report(job, rows, receipt, materials, proposals)
    data = {
        "status": "READY",
        "method": document["method"],
        "topics": document["topics"],
        "scope": document["scope"],
        "summary": document["summary"],
    }
    text = document["summary"]
    if job.get("degraded_reason") == "VECTOR_INDEX_UNAVAILABLE":
        text += "材料超出直读预算，向量索引不可用，本次按关键词归类。"
    elif job.get("degraded_reason"):
        text += "材料超出直读预算，本次按关键词归类。"
    if job["mode"] == "BATCH_LLM" and job["selection"]["screened"] < job["selection"]["groups"]:
        text += "主题依据抽取的 320 组材料，未入选内容仍保留在快照中。"
    if job["mode"] == "REPRESENTATIVE_LLM":
        text += "主题仅依据所选代表材料，不能据此推断全量占比。"
        if job["selection"].get("neighbor_degraded"):
            text += "近邻索引暂不可用，已按本次快照的向量分组。"
        if job["selection"]["rerank_degraded"]:
            text += "重排未完成的候选已按原序选取。"
    if job.get("video_fallback_reason"):
        text += "视频分析暂不可用，本次仅依据留言。"
    tools = ["analyze_video_content"] if job.get("video") or "video_usage" in job else []
    if not report:
        for topic in document["topics"][:3]:
            rep = topic["representatives"][0]
            text += f"\n{topic['title']} · {rep['id']}「{rep['text']}」"
        return _result(job, text, data, tools + ["analyze_feedback", "read_result"])
    if job.get("video"):
        await targets.VideoAccess(str(request["videoId"])).require(svc.bridge, task.principal)
        await attach_pictures(svc, task.principal, document)
    aid = "rp_" + str(uuid4())
    url = f"/api/agent/runs/{task.run_id}/reports/{aid}"
    job.update(artifact_id=aid, report=document)
    data.update(artifactId=aid, url=url, jsonUrl=url + "/json")
    artifact = {
        "id": aid,
        "name": document["title"],
        "mediaType": "text/html",
        "content": render(document, rows),
        "evidenceId": job["evidence_id"],
    }
    return _result(
        job,
        text + f"\n[查看反馈报告]({url})（需登录）",
        data,
        tools + ["prepare_feedback_materials", "generate_feedback_report"],
        [artifact],
    )


def _pending(task, message, hint, video_id=None):
    """Keep the resolved clause, not an ordinal such as '第二项', across turns."""
    anchor = task.previous.get("feedbackRequestedAt") if task.reply_to else None
    return clarify(
        hint,
        feedbackPending=True,
        feedbackInstruction=message,
        feedbackRangePending=bool(video_id),
        feedbackRequestedAt=anchor or (task.requested_at or datetime.now(UTC)).isoformat(),
        videoId=video_id,
    )


def playback_reply(value):
    """Allow one purpose for a playback correction. The bounds parser validates times."""
    value = value.strip(" ，,。！!？?")
    return bool(re.fullmatch(r"[0-9\s第秒分s至到–—~～:.\-，,的画面片段区间从为是]+", _VIDEO.sub("", value)))


def _supplement(task, ids):
    """A blank field can be supplied, but an existing scope cannot be replaced."""
    prior = task.previous
    instruction = prior.get("feedbackInstruction")
    if not instruction or not prior.get("feedbackRequestedAt"):
        return clarify("请重新说明视频、反馈来源和所需时间范围。")
    value = task.message.strip(" ，,。！!？?")
    if prior.get("feedbackRangePending"):
        video_id = prior.get("videoId")
        if ids - {video_id} or task.context.get("videoId", video_id) != video_id:
            return clarify("视频编号与已选任务不一致，请重新说明需求。")
        # The reply is a playback position, never a new date, report flag,
        # source or instruction. The playback parser below validates the numbers.
        if not playback_reply(value):
            return clarify("请重新说明视频、取材条件、交付要求和画面区间。")
        ids.add(video_id)
    elif valid_id(value):
        ids.add(value)
    elif not _VIDEO.fullmatch(value):
        return _pending(task, instruction, "请仅提供一个视频编号，例如“视频1001”。")
    return instruction


async def execute(svc, task: Task) -> Outcome:
    prior, message = task.previous, task.message
    if prior.get("feedbackConsent") and (task.reply_to or text_only(message)):
        source = await consent.resolve(svc, task)
        if isinstance(source, Outcome):
            return source
        goal = "观众反馈报告" if source.get("report_requested", True) else "观众反馈"
        return await _execute_job(svc, task, goal, str(source["request"]["videoId"]), source=source)
    if text_only(message) and not task.reply_to:
        return Outcome(clarification="请先指定一份需要继续的反馈报告。", route="CLARIFY")
    ids = explicit_ids(scope.unquoted(message))
    if task.reply_to and prior.get("feedbackPending"):
        message = _supplement(task, ids)
        if isinstance(message, Outcome):
            return message
    quoted = literal_target(message)
    literal = quoted[1] if quoted else None
    if quoted:
        message = message[: quoted.start(1)] + message[quoted.end(1) :]
    subject = targets.resolve(scope.unquoted(message), task.context.get("videoId"), supplied=frozenset(ids))
    if subject.conflict:
        return Outcome(
            clarification="请只指定一个与当前页面一致的视频编号。",
            route="CLARIFY",
        )
    video_id = subject.video_id
    control = scope.unquoted(message)
    historic = re.search(r"刚才|刚刚|上次|上轮|上一轮|历史|之前", control)
    if literal is None and (
        _QUOTE.search(control) or _SEARCH.search(control) and (prior.get("feedbackRunId") or historic)
    ):
        from ..history import latest_job

        job = await latest_job(svc, task, report="报告" in control)
        if not job:
            return Outcome(clarification="当前会话没有匹配的反馈快照。", route="CLARIFY")
        return await search_history(svc, task, job, message)
    if not video_id:
        return _pending(task, task.message, "请提供要分析的视频编号，例如“视频1001”。")
    if task.reply_to and prior.get("feedbackPending") and windows.publication_requested(control):
        from ..video_discovery import context

        page = await context(svc.bridge, task.principal, video_id)
        task = replace(task, published_at=page["publishedAt"])
    return await _execute_job(svc, task, message, video_id, literal=literal)


async def search_history(svc, task, job, message):
    """Search a previously selected frozen snapshot. Never export a new one."""
    from ..history import authorized_source

    facts, rows, generated = await authorized_source(
        svc, task, job["job_id"], job["evidence_id"], job.get("artifact_id")
    )
    await targets.VideoAccess(str(job["request"]["videoId"])).require(svc.bridge, task.principal)
    result = _search(job, rows, message, historical=True, facts=facts, generated=generated)
    if result.evidence:
        result.evidence[0]["id"] = "fb_" + uuid4().hex
        result.evidence[0]["feedback"].update(
            historical=True,
            generated_at=generated,
            source_run_id=job["job_id"],
            source_evidence_id=job["evidence_id"],
        )
        result.meta["sourceEvidenceId"] = job["evidence_id"]
    return result


async def _execute_job(svc, task, message, video_id, *, literal=None, source=None):
    p = task.principal
    job = await svc.store.get(p.owner, JOBS, task.run_id)
    # A confirmed handoff authorizes and saves its own verified chunks. A
    # fresh request must not leave an analysis job behind on scope denial.
    pending_admission = not job and not source
    if not job:
        selection = scope.parse(message)
        if not source and (selection.conflict or not selection.sources):
            return Outcome(
                clarification="请确认本次需要使用哪些来源（评论、弹幕、画面），并重新说明分析需求。",
                route="CLARIFY",
            )
        request = source["request"] if source else _range(task, message, video_id, selection=selection)
        job = new_job(svc, task, request, selection=selection)
        job.update(workflow="feedback-v2", instruction=message, literal=literal)
        if source:
            job.update(feedback_only=True, include_visual=False)
            await consent.copy_verified(svc, task, source, job)
        else:
            # An explicit final instruction to use only written feedback also
            # prevents contacting vision when the deployment requires confirmation.
            if literal:
                job["include_visual"] = False
            job["require_visual"] = require_visual(svc, message) and not literal and not job["feedback_only"]
            if job["require_visual"] or job["include_visual"]:
                from ..video.playback import InvalidRange, Playback

                correcting = task.reply_to and task.previous.get("feedbackRangePending")
                clean = scope.unquoted(task.message if correcting else message)
                try:
                    selection = Playback.parse(
                        clean,
                        task.context,
                        video_id,
                        feedback=True,
                        required=bool(correcting),
                        current=bool(re.search(r"当前播放|当前片段|(?:当前|刚才|这段)(?:的)?画面", clean)),
                    )
                    if selection.anchor_ms:
                        # Persist the cursor before authorization. Only an authorized
                        # media source can turn it into a bounded sampling interval.
                        job["video_anchor_ms"] = selection.anchor_ms
                        if version := task.context.get("sourceVersion"):
                            job["required_version"] = version
                    elif selection.interval:
                        job["video_interval"] = list(selection.interval)
                except InvalidRange:
                    return _pending(
                        task, message, "请指定一个完整的画面区间，例如00:02到00:06，最长120秒。", video_id
                    )
        if source:
            await persist(svc.store, p.owner, job)
    else:
        if not recoverable(job):
            raise AgentError("OPERATION_RESULT_UNKNOWN")
        if meter := usage.get():
            meter.calls, meter.tokens = spend(job)
        if job.get("revision") != policy(svc)[1]:
            raise AgentError("ANALYSIS_REVISION_UNAVAILABLE")
    try:
        if source and (source["job_id"] != job.get("confirmed_from") or source["request"] != job["request"]):
            raise AgentError("INVALID_OPERATION_STATE")
        if job["job_id"] != task.run_id or str(job["request"]["videoId"]) != video_id:
            raise AgentError("INVALID_OPERATION_STATE")
        if datetime.now(UTC) >= datetime.fromisoformat(job["deadline"]):
            raise AgentError("DEADLINE_EXCEEDED")
        access = targets.VideoAccess(video_id)
        await access.require(svc.bridge, p)
        if "report_requested" in job and (version := job.get("required_version")):
            # Renewal must recheck the frozen version before another snapshot or paid analysis.
            await svc.check_meta(p, access.metadata(version))
        pending_anchor = "video_anchor_ms" in job
        if pending_anchor:
            from ..video.analysis import current_window

            if (
                job.get("feedback_only")
                or job.get("video_interval")
                or not (job.get("require_visual") or job.get("include_visual"))
            ):
                raise AgentError("INVALID_OPERATION_STATE")
            start, end, version = await current_window(
                svc, p, video_id, job["video_anchor_ms"], job.get("required_version")
            )
            job.update(video_interval=[start, end], required_version=version)
            del job["video_anchor_ms"]
        if pending_admission or pending_anchor:
            await persist(svc.store, p.owner, job)
            pending_admission = False
        result = await _process(svc, task, job, message, literal=literal)
        await access.require(svc.bridge, p)
        job.update(
            phase="NEEDS_INPUT" if result.clarification else "READY",
            completed_work=2 + len(job.get("steps", {})),
            error_code="",
        )
        await persist(svc.store, p.owner, job, result=result)
        return result
    except AgentError as exc:
        expired = exc.code in ("UNAUTHORIZED", "AUTH_CONTEXT_EXPIRED", "WAITING_AUTH")
        if pending_admission and not expired:
            raise
        if expired and uncertain(job):
            job.update(phase="FAILED", error_code="OPERATION_RESULT_UNKNOWN")
            await persist(svc.store, p.owner, job)
            raise AgentError("OPERATION_RESULT_UNKNOWN") from exc
        job.update(phase="WAITING_AUTH" if expired else "FAILED", error_code=exc.code)
        await persist(svc.store, p.owner, job)
        if expired:
            raise AgentError("WAITING_AUTH") from exc
        raise
