"""One run owns one immutable query and snapshot. Never replay a reserved model call."""

import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from ..business import valid_id
from ..contracts import AgentError, Outcome, Task
from ..model import usage
from ..query import explicit_ids
from .materials import DIRECT_BYTES, MODEL_INSTRUCTION, Materials
from .reading import original, original_text, ranked, search_feedback
from .reports import build_report, playback, playback_text, render
from .snapshot import SHANGHAI, compact, export
from .stores import JOBS, load_chunks, persist, save_chunks
from .vectors import select

_REPORT = re.compile(r"报告|简报|报表")
_RANK = re.compile(r"热评|高赞|最高赞|赞数|点赞|排行")
_QUOTE = re.compile(r"[CcDd]:[1-9][0-9]{0,18}")
_SEARCH = re.compile(r"搜索|查找|搜一下|原话|原文|提到|提及")
_TREND = re.compile(r"峰值|高峰|密集|最[多热]|分布|活跃|播放位置|哪个片段|时间轴|哪一秒")
_NUMERALS = dict(zip("一二三四五六七八九十", range(1, 11)))


def matches(message: str) -> bool:
    if _QUOTE.search(message) or re.search(
        r"热评|吐槽|观众反馈|观众意见|观众建议|粉丝反馈|反馈报告|观众反应", message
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


def _range(task: Task, message: str, video_id: str) -> dict:
    end = (task.requested_at or datetime.now(UTC)).astimezone(SHANGHAI).replace(microsecond=0, tzinfo=None)
    day = end.replace(hour=0, minute=0, second=0)
    when = re.search(r"昨天|前天|今天|[0-9]{4}-[0-9]{2}-[0-9]{2}", message)
    recent = re.search(r"(?:近|过去)\s*(\d+|[一二三四五六七八九十])\s*天", message)
    if when:
        if when[0] in ("昨天", "前天", "今天"):
            start = day - timedelta(days={"昨天": 1, "前天": 2, "今天": 0}[when[0]])
        else:
            try:
                start = datetime.fromisoformat(when[0])
            except ValueError as exc:
                raise AgentError("INVALID_ANALYSIS_RANGE") from exc
        if start < day - timedelta(days=30) or start >= end:
            raise AgentError("INVALID_ANALYSIS_RANGE")
        end = min(start + timedelta(days=1), end)
    elif re.search(r"全部|所有|全量|历史以来", message):
        start = datetime(1970, 1, 1)
    else:
        days = int(_NUMERALS.get(recent[1], recent[1])) if recent else 7
        if not 1 <= days <= 30:
            raise AgentError("INVALID_ANALYSIS_RANGE")
        start = end - timedelta(days=days)
    comments = bool(re.search("评论|留言|热评", message))
    bullets = "弹幕" in message
    sources = ["COMMENT", "DANMAKU"] if comments == bullets else ["COMMENT"] if comments else ["DANMAKU"]
    return {"videoId": int(video_id), "start": start.isoformat(), "end": end.isoformat(), "sources": sources}


async def prepare_for_draft(svc, task: Task, video_id: str) -> dict:
    rows, receipt = await export(svc.bridge, task.principal, _range(task, "观众反馈", video_id))
    materials = Materials(rows)
    topics = materials.rule_topics()
    cards = materials.confirm(topics)[0] if topics else []
    await svc.bridge.require(task.principal, video_id)
    return {
        "videoId": int(video_id),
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


def _result(job: dict, text: str, data: dict, tools: list[str], artifacts=None) -> Outcome:
    request = job["request"]
    facts = {
        "jobId": job["job_id"],
        "request": request,
        "demo": job["demo"],
        **job["manifest"]["receipt"],
        **data,
    }
    meta = {"videoId": str(request["videoId"]), "feedbackRunId": job["job_id"]}
    if job.get("video"):
        meta["videoEvidence"] = {"videoId": meta["videoId"], "sourceVersion": job["video"]["sourceVersion"]}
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
    if not 1 <= limit <= 10:
        raise AgentError("INVALID_ARGUMENTS")
    selected = ranked(rows)[:limit]
    text = "按已知点赞数降序，未知值排在末尾。" if rows else "这个时间段没有评论。"
    for unit in selected:
        likes = f"{unit.likeCount} 赞" if unit.likeCount is not None else "赞数未知"
        text += f"\n{unit.id}（{likes}）{unit.text[:300]}" + ("…" if len(unit.text) > 300 else "")
    return _result(
        job,
        text,
        {
            "protocol": "feedback-ranked-comments-v1",
            "originals": [{**original(u), "text": u.text[:300]} for u in selected],
            "next_offset": len(selected),
            "complete": len(rows) == len(selected),
        },
        ["analyze_feedback", "read_result"],
    )


def _search(job, rows, message, historical=False):
    if match := _QUOTE.search(message):
        data = original_text(rows, match[0].upper())
        text = f"{data['id']} 的原文\n{data['text']}"
        tools = ["read_result"]
    else:
        term = re.search(r'[“「‘"]([^”」’"]{1,120})[”」’"]', message)
        if not term:
            term = re.search(r"(?:提到|提及)(?:的)?\s*([^，。？?]{1,120})", message)
        if not term:
            term = re.search(r"(?:搜索|查找)\s*([^，。？?]{1,120})", message)
        if not term:
            return Outcome(clarification="请提供原文编号，或用引号标出要搜索的关键词。", route="CLARIFY")
        data = search_feedback(rows, term[1], include_context=not historical)
        text = f"正文命中 {data['direct_text_matches']} 条，仅父评论命中 {data['context_only_matches']} 条。"
        for item in data["top_direct_matches"]:
            text += f"\n{item['id']} · {item['text']}"
        tools = ["search_feedback"]
    prefix = (
        ["read_report"]
        if historical and job.get("artifact_id")
        else ["read_result"]
        if historical
        else ["analyze_feedback"]
    )
    return _result(job, text, data, prefix + tools)


def _empty(job, rows):
    if not rows:
        text = "这个时间段没有评论或弹幕。"
    elif all(unit.author for unit in rows):
        text = "这个时间段只有创作者本人的留言。"
    else:
        text = "观众留言仅含空白、纯表情、提及或过短互动，暂无可归纳的内容。"
    return _result(job, text, {"status": "NO_FEEDBACK", "eligible": 0}, ["analyze_feedback"])


async def _analyze(svc, task, job, message, materials):
    if re.search(r"结合.*(?:画面|视频内容)|对照.*画面|画面.*(?:分析|报告)", message) and "video" not in job:
        from ..video import analyze

        try:
            facts = await analyze(
                svc,
                task.principal,
                str(job["request"]["videoId"]),
                source_version=task.context.get("sourceVersion"),
            )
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
        except AgentError as exc:
            if exc.code not in ("VIDEO_MODEL_TIMEOUT", "VIDEO_MODEL_UNAVAILABLE"):
                raise
            job["video_fallback_reason"] = exc.code
    job["mode"] = "KEYWORDS"
    if svc.model is None:
        return materials.rule_topics()
    size, payload = materials.projection()
    if size > DIRECT_BYTES:
        size, payload = await select(svc, task.principal, job, materials)
        if not payload:
            return materials.rule_topics()
        job["mode"] = "REPRESENTATIVE_LLM"
    else:
        job["mode"] = "DIRECT_LLM"
    if "proposal" not in job:
        if job["model_calls"]:
            raise AgentError("MODEL_RESULT_UNKNOWN")
        await svc.bridge.require(task.principal, str(job["request"]["videoId"]))
        job.update(model_calls=1, charged_tokens=size, usage="RESERVED_BYTES")
        await persist(svc.store, task.principal.owner, job)
        meter = usage.get()
        before = meter.tokens if meter else 0
        try:
            output = await svc.model.complete(MODEL_INSTRUCTION, compact(payload).decode())
        finally:
            if meter and meter.tokens > before:
                job.update(charged_tokens=meter.tokens - before, usage="PROVIDER_OR_RESERVATION")
        topics = materials.parse_topics(output, job.get("selected"))
        job["proposal"] = output
        await persist(svc.store, task.principal.owner, job)
        return topics
    return materials.parse_topics(job["proposal"], job.get("selected"))


async def _process(svc, task, job, message):
    p, store, request = task.principal, svc.store, job["request"]
    if "manifest" in job:
        rows, receipt = await load_chunks(store, p.owner, job)
    else:
        rows, receipt = await export(svc.bridge, p, request)
        await svc.bridge.require(p, str(request["videoId"]))
        job["manifest"] = await save_chunks(store, p.owner, job, rows, receipt)
    job.update(phase="ANALYZING", completed_work=1, error_code="")
    await persist(store, p.owner, job)
    report = bool(_REPORT.search(message))
    if not report and request["sources"] == ["COMMENT"] and _RANK.search(message):
        return _ranked(job, rows, message)
    if not report and "弹幕" in message and _TREND.search(message):
        trend = playback(rows)
        return _result(job, playback_text(trend), {"playback": trend}, ["analyze_danmaku"])
    if not report and _SEARCH.search(message):
        return _search(job, rows, message)
    materials = Materials(rows)
    if not materials.eligible:
        return _empty(job, rows)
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
    if job.get("degraded_reason"):
        text += "材料超出直读预算，本次按关键词归类。"
    if job["mode"] == "REPRESENTATIVE_LLM":
        text += "主题仅依据所选代表材料，不能据此推断全量占比。"
        if job["selection"]["rerank_degraded"]:
            text += "重排未完成的候选已按原序选取。"
    if job.get("video_fallback_reason"):
        text += "视频分析暂不可用，本次仅依据留言。"
    tools = ["analyze_video_content"] if job.get("video") or job.get("video_fallback_reason") else []
    if not report:
        for topic in document["topics"][:3]:
            rep = topic["representatives"][0]
            text += f"\n{topic['title']} · {rep['id']}「{rep['text']}」"
        return _result(job, text, data, tools + ["analyze_feedback", "read_result"])
    aid = "rp_" + str(uuid4())
    url = f"/api/agent/runs/{task.run_id}/reports/{aid}"
    job.update(artifact_id=aid, report=document)
    data.update(artifactId=aid, url=url, jsonUrl=url + "/json")
    artifact = {
        "id": aid,
        "name": document["title"],
        "mediaType": "text/html",
        "content": render(document),
        "evidenceId": job["evidence_id"],
    }
    return _result(
        job,
        text + f"\n[查看反馈报告]({url})（需登录）",
        data,
        tools + ["prepare_feedback_materials", "generate_feedback_report"],
        [artifact],
    )


async def execute(svc, task: Task) -> Outcome:
    p, prior, message = task.principal, task.previous, task.message
    ids = explicit_ids(message)
    if task.reply_to and prior.get("feedbackPending"):
        if valid_id(message.strip()):
            ids.add(message.strip())
        message = prior.get("message", "") + " " + message
    video_id = task.context.get("videoId")
    if len(ids) > 1 or (ids and video_id and video_id not in ids) or not all(valid_id(v) for v in ids):
        return Outcome(
            clarification="请只指定一个与当前页面一致的视频编号。",
            route="CLARIFY",
            meta={"feedbackPending": True},
        )
    video_id = next(iter(ids), video_id)
    historic = re.search(r"刚才|刚刚|上次|上轮|上一轮|历史|之前", message)
    if _QUOTE.search(message) or _SEARCH.search(message) and (prior.get("feedbackRunId") or historic):
        from ..history import authorized_source, latest_job

        job = await latest_job(svc, task, report="报告" in message)
        if not job:
            return Outcome(clarification="当前会话没有匹配的反馈快照。", route="CLARIFY")
        _, rows, generated = await authorized_source(
            svc, task, job["job_id"], job["evidence_id"], job.get("artifact_id")
        )
        result = _search(job, rows, message, historical=True)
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
    if not video_id:
        return Outcome(
            clarification="请提供要分析的视频编号，例如“视频1001”。",
            route="CLARIFY",
            meta={"feedbackPending": True},
        )
    job = await svc.store.get(p.owner, JOBS, task.run_id)
    if not job:
        anchor = task.requested_at or datetime.now(UTC)
        timeout = min(svc.settings.timeout, 3600)
        job = {
            "job_id": task.run_id,
            "request": _range(task, message, video_id),
            "phase": "SNAPSHOTTING",
            "deadline": (anchor + timedelta(seconds=timeout)).isoformat(),
            "completed_work": 0,
            "demo": svc.bridge.base_url is None,
            "model_calls": 0,
            "charged_tokens": 0,
            "error_code": "",
            "evidence_id": "fb_" + uuid4().hex,
        }
        await persist(svc.store, p.owner, job)
    elif meter := usage.get():
        # Reauthorization starts a fresh worker. Preserve already incurred charges in the final trace.
        meter.calls += job["model_calls"]
        meter.tokens += job["charged_tokens"]
    try:
        if job["job_id"] != task.run_id or str(job["request"]["videoId"]) != video_id:
            raise AgentError("INVALID_OPERATION_STATE")
        if datetime.now(UTC) >= datetime.fromisoformat(job["deadline"]):
            raise AgentError("DEADLINE_EXCEEDED")
        await svc.bridge.require(p, video_id)
        result = await _process(svc, task, job, message)
        await svc.bridge.require(p, video_id)
        job.update(phase="READY", completed_work=2, error_code="")
        await persist(svc.store, p.owner, job)
        return result
    except AgentError as exc:
        expired = exc.code in ("UNAUTHORIZED", "AUTH_CONTEXT_EXPIRED", "WAITING_AUTH")
        job.update(phase="WAITING_AUTH" if expired else "FAILED", error_code=exc.code)
        await persist(svc.store, p.owner, job)
        if expired:
            raise AgentError("WAITING_AUTH") from exc
        raise
