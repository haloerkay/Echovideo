"""Freeze the video and playback boundary before invoking the media adapter."""

import re
from html import escape
from uuid import uuid4

from .. import constraints, targets
from ..contracts import Outcome, Task
from .analysis import analyze, analyze_current
from .bridge import changed, check, demo_has_audio, normalize_source, now, video, window
from .playback import CURRENT, InvalidRange, MissingCursor, Playback
from .playback import bounds as bounds
from .transcripts import Query, read

SCREEN = re.compile(r"读屏|屏幕.*(?:文字|显示|写|字样)|画面.*(?:文字|写着|字幕)|可见文字")


def matches(message):
    if re.search(r"播放量|点赞|收藏|评论|弹幕|指标|我(?:的|发布)|反馈|数据报告|观看量", message):
        return False
    if not re.search(r"视频|播放|片段|这段|这里|画面|剧情|对白|第.{0,5}[秒分]", message) and re.search(
        r"什么是|是什么意思|科普|区别|如何|比较|差异|有什么不同", message
    ):
        return False
    return bool(
        SCREEN.search(message)
        or re.search(
            "解释(?:一下)?这里|当前播放|当前片段|剧情|对白|(?:分析|看看|描述|概括|复盘).{0,10}(?:镜头|片段)",
            message,
        )
        or re.search(
            r"视频.*(?:概览|内容|讲|发生|动作|画面|报告|分析|概括|总结|说了|字幕|转写|对白|声音|说的|片段|讲的)|"
            r"(?:概括|看|总结|概述|介绍|分析|解读|讲讲|看看).{0,10}视频|画面|转写|台词|读字幕|"
            r"(?:刚才|刚刚|这一段|这段|片段).*(?:说|讲|发生|做|看|什么)|(?:秒|片段).*(?:内容|发生)",
            message,
        )
    )


def time_label(value):
    seconds, rest = divmod(value, 1000)
    return f"{seconds // 60:02d}:{seconds % 60:02d}" + (f".{rest:03d}" if rest else "")


def period(data):
    return f"{time_label(data['startMs'])}–{time_label(data['endMs'])}"


def report(facts, eid):
    rows = "".join(f"<li>{time_label(m['atMs'])} · {escape(m['observation'])}</li>" for m in facts["moments"])
    audio = (
        "<h2>区间转写</h2><p>" + escape(facts["transcript"]) + "</p>"
        if facts["transcript"]
        else "<p>未获得可靠音频转写。</p>"
    )
    coverage = "含整段音频转写，不代表逐句时刻。" if facts["transcript"] else "未获得音频转写。"
    return (
        f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" '
        f'content="width=device-width, initial-scale=1"><title>视频内容报告</title>'
        "<style>body{margin:2rem auto;padding:0 1.2rem;max-width:48rem;background:#fafbf8;color:#182e2a;"
        "font:16px/1.75 system-ui,sans-serif;overflow-wrap:anywhere}h2{font-size:1.15rem}"
        "li{padding:.5rem 0;border-bottom:1px solid #d6e4de}details{color:#48615c}</style>"
        f"<main><h1>视频内容报告</h1><p>{escape(facts['summary'])}</p><h2>采样画面</h2>"
        f"<p>播放范围 {period(facts)}，共 {len(facts['sampledAtMs'])} 帧。{coverage}采样可能遗漏短暂事件，不能确认连续动作或因果。</p>"
        f"<ul>{rows}</ul>{audio}<details><summary>视频证据引用</summary>{escape(eid)} · "
        f"{escape(facts['sourceVersion'])}</details><p>本报告只分析视频内容，未读取评论和弹幕。</p></main></html>"
    )


def transcript_text(facts):
    """Deterministic delivery can only quote verified fragments or disclose a gap."""
    if facts["kind"] == "transcript-availability-v1":
        return f"{period(facts['requested'])} 视频源没有音轨，无法核实对白。未读取公开转写。"
    excerpts = facts["fragments"]
    text = (
        "\n".join(f"{period(item)}  {item['text']}" for item in excerpts)
        or "该范围暂无可核实的转写，无法确认对白。"
    )
    if facts["missingRanges"]:
        text += "\n转写尚未覆盖 " + "、".join(map(period, facts["missingRanges"])) + "。"
    if any(item["precision"] == "CLIP" for item in excerpts):
        text += "\n时间标记为整段音频的范围。"
    return text


async def silent_source_answer(v, p, vid, q, meta):
    """Versioned track availability for a silent demo asset, never a public transcript."""
    origin = meta["videoEvidence"]
    check(origin.get("hasAudio") is False and origin["videoId"] == vid and meta["readable"] is False)
    await recheck(v.svc, p, origin)
    changed(origin["sourceVersion"] == q.sourceVersion)
    end = q.endMs if q.mode == "INTERVAL" else q.anchorMs
    start = q.startMs if q.mode == "INTERVAL" else max(0, end - 60_000)
    check(0 <= start < end <= origin["durationMs"])
    context = {
        "tenantId": p.tenant,
        "videoId": vid,
        "domain": "owner",
        "sourceVersion": q.sourceVersion,
        "durationMs": origin["durationMs"],
        "mode": q.mode,
        **window(q.startMs or 0, end),
    }
    facts = {
        "kind": "transcript-availability-v1",
        "context": context,
        "requested": window(start, end),
        "status": "NO_AUDIO_TRACK",
        "fragments": [],
        "readAt": now().isoformat(),
    }
    return Outcome(
        transcript_text(facts),
        meta=meta,
        evidence=[{"transcript": facts}],
        tools=["read_video_transcript"],
    )


async def transcript_answer(v, p, vid, q, meta):
    bundle = await read(v, p, vid, q)
    identity = bundle["identity"]
    if expected := meta.get("videoEvidence"):
        changed(expected.get("identity") == identity)
    asset = identity["asset"]
    excerpts = bundle["excerpts"]
    for row in excerpts:
        changed(await read(v, p, vid, q, row["citationId"]) == row)
    changed(await v.identity(p, vid) == identity)
    context = {
        "tenantId": p.tenant,
        "videoId": vid,
        "sourceVersion": q.sourceVersion,
        "domain": "public",
        "epoch": asset["revocationEpoch"],
        "durationMs": identity["durationMs"],
        "stageVersion": v.stage,
        "mode": q.mode,
        **window(q.startMs or 0, q.endMs or q.anchorMs),
    }
    facts = {
        "kind": "audio-transcript-v1",
        "context": context,
        "fragments": excerpts,
        "readAt": now().isoformat(),
        **{k: bundle[k] for k in ("requested", "status", "processedRanges", "missingRanges", "limitations")},
    }
    meta["videoEvidence"] = expected or {"videoId": vid, "identity": identity}
    return Outcome(
        transcript_text(facts), meta=meta, evidence=[{"transcript": facts}], tools=["read_video_transcript"]
    )


async def execute(svc, task: Task):
    message = task.message
    ctx = task.context
    correcting = None
    if task.reply_to and task.previous.get("videoPending"):
        correcting = task.previous.get("videoRangePending")
        if not correcting and re.fullmatch(r"[1-9][0-9]{0,18}", message):
            message = "视频" + message
        if not correcting:
            message = message + " " + task.previous["message"]
        ctx = ctx or task.previous.get("context", {})
    v = video(svc)
    subject = targets.resolve(message, ctx.get("videoId"), fallback=task.previous.get("videoId"))
    vid = subject.video_id
    meta = {"readable": True}

    def clarify(prompt):
        meta["videoPending"] = True
        return Outcome(clarification=prompt, meta=meta, tools=["ask_clarification"])

    if subject.conflict or (correcting and task.previous.get("videoId") != vid):
        return clarify("请指定一条需要分析的视频。")
    if not vid:
        return clarify("请打开目标视频，或提供视频编号。")
    meta["videoId"] = vid
    source_version = ctx.get("sourceVersion") if ctx.get("videoId") == vid else None
    screen = bool(SCREEN.search(message))
    report_required = "报告" in message
    speech = bool(re.search(r"转写|读字幕|语音识别|逐字稿|对话字幕", message)) and not screen
    if correcting:
        screen, report_required, speech = (correcting[key] for key in ("screen", "report", "speech"))
    try:
        selection = Playback.parse(
            message,
            ctx,
            vid,
            transcript=speech,
            current=screen or CURRENT.search(message),
            required=bool(correcting),
        )
    except MissingCursor:
        return clarify("请在对应的视频页面提供当前播放点，或说明起止时间。")
    except InvalidRange:
        meta["videoRangePending"] = {"screen": screen, "report": report_required, "speech": speech}
        return clarify(
            "请提供一个完整播放区间，例如第2秒到第6秒或00:02至00:06。结束位置最多为1小时，视频分析限120秒，转写检索限300秒。"
        )
    bounded = selection.interval
    if bounded:
        meta["windowSource"] = "explicit_range"
    elif selection.anchor_ms:
        meta["windowSource"] = "current_playback_default"
    if speech and selection.anchor_ms:
        start, end = None, selection.anchor_ms
    else:
        start, end, source_version = await selection.resolve(svc, task.principal, vid, source_version)
    if speech:
        if report_required or end is None or not source_version:
            return clarify("转写问答需要播放器当前的视频版本和播放点或明确区间，暂不支持生成转写报告。")
        check(v.transcript_chat and v.transcripts, "VIDEO_CONTENT_UNAVAILABLE", 503)
        req = window(start, end) if bounded else {"anchorMs": end}
        q = Query(
            mode="INTERVAL" if bounded else "CURRENT",
            sourceVersion=source_version,
            query=message[:500],
            **req,
        )
        return await transcript_answer(v, task.principal, vid, q, meta)
    if screen and report_required:
        return clarify("请确认需要读取画面文字，还是生成视频内容报告。")
    refresh = bool(re.search("重新分析|强制刷新|重新识别", message))
    if meta.get("windowSource") == "current_playback_default" and not (screen or refresh or report_required):
        parts = await analyze_current(svc, task.principal, vid, start, end, source_version)
        constraints.coverage(parts, vid, source_version, start, end)
    else:
        parts = [
            await analyze(
                svc, task.principal, vid, start, end, source_version, screen=screen, refresh=refresh
            )
        ]
        constraints.clip(parts[0], vid, source_version, start, end)
    facts = parts[0]
    meta["videoEvidence"] = {"videoId": vid, "sourceVersion": facts["sourceVersion"]}
    outcome = Outcome(
        meta=meta,
        evidence=[{"id": f"e{i}", "videoContent": item} for i, item in enumerate(parts, 1)],
        tools=["analyze_video_content"],
    )
    if screen:
        lines = dict.fromkeys(line for row in facts["moments"] for line in row["observation"].splitlines())
        outcome.text = period(facts) + " 采样画面\n" + ("\n".join(lines) or "未能确认清楚可读的文字。")
    elif report_required:
        aid = "rp_" + str(uuid4())
        url = f"/api/agent/runs/{task.run_id}/reports/{aid}"
        outcome.artifacts.append(
            {
                "id": aid,
                "name": "视频内容报告",
                "mediaType": "text/html",
                "evidenceId": "e1",
                "content": report(facts, "e1"),
            }
        )
        outcome.tools.append("create_video_report")
        outcome.text = f"视频内容报告已生成。\n[查看 HTML 报告]({url})（需登录鉴权）"
    else:
        lines = []
        if start is not None and facts["startMs"] < start:
            lines.append(
                f"目标区间 {period(window(start, end))}。下列材料包含更早的已观看内容，按原始范围列出。"
            )
        if len(parts) > 1:
            lines.append("相邻材料有 1 秒重叠，重复的对白或画面可能来自同一事件。")
        for item in parts:
            samples = "、".join(map(time_label, item["sampledAtMs"]))
            speech_text = (
                "区间转写：" + item["transcript"]
                if item["transcript"]
                else "没有可靠的音频转写，无法确认对白。"
            )
            lines.append(f"{period(item)} 采样概览\n{item['summary']}\n{speech_text}\n采样点 {samples}。")
        outcome.text = "\n".join(lines) + "短暂事件可能漏采，无法据此确定精确发生时间。"
    return outcome


async def recheck(svc, p, evidence):
    """Reauthorize delivery and historical reads, including after withdrawal and republication."""
    v = video(svc)
    vid = evidence["videoId"]
    if "hasAudio" in evidence:
        check(v.demo and evidence["hasAudio"] is False and not demo_has_audio(vid))
        await targets.VideoAccess(vid).require(svc.bridge, p)
        source = normalize_source(await v.source(p, vid), vid)
        changed(
            source["sourceVersion"] == evidence["sourceVersion"]
            and source["durationMs"] == evidence["durationMs"]
        )
    elif "identity" in evidence:
        changed(await v.identity(p, vid) == evidence["identity"])
        if "sourceVersion" in evidence:
            # An autonomous plan binds both bridges. The public transcript may
            # lag a new media source even when its own epoch has not changed.
            source = normalize_source(await v.source(p, vid), vid)
            changed(
                source["sourceVersion"]
                == evidence["sourceVersion"]
                == evidence["identity"]["asset"]["sourceVersion"]
                and source["durationMs"] == evidence["identity"]["durationMs"]
            )
    else:
        changed((await v.source(p, vid))["sourceVersion"] == evidence["sourceVersion"])
