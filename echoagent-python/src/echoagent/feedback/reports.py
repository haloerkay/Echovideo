"""Private, script-free HTML and creator-only JSON views of the same report."""

import re
from collections import Counter
from html import escape

from ..contracts import AgentError
from .materials import Materials, Proposal
from .pictures import picture_html
from .reading import ranked
from .snapshot import SHANGHAI, Receipt, Unit

CSP = "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"


def _bounds(bounds):
    if (
        not isinstance(bounds, (tuple, list))
        or len(bounds) != 2
        or any(type(ms) is not int for ms in bounds)
        or not 0 <= bounds[0] < bounds[1] < 2**63
    ):
        raise AgentError("INVALID_EVIDENCE")
    return tuple(bounds)


def playback(rows: list[Unit], job: dict | None = None, *, expected: int | None = None) -> dict:
    """Use the verified video or requested clip, never the snapshot's send-time window."""
    bullets = [u for u in rows if u.source == "DANMAKU"]
    if expected is not None and expected != len(bullets):
        raise AgentError("INVALID_EVIDENCE")
    video = (job or {}).get("video")
    bounds = (job or {}).get("video_interval")
    if bounds is not None:
        bounds = _bounds(bounds)
    if video is not None:
        if not isinstance(video, dict):
            raise AgentError("INVALID_EVIDENCE")
        observed = _bounds((video.get("startMs"), video.get("endMs")))
        if bounds is not None and bounds != observed:
            raise AgentError("INVALID_EVIDENCE")
        bounds = observed
    positions = [u.playbackMs for u in bullets if u.playbackMs is not None and 0 <= u.playbackMs < 2**63 - 1]
    start, end = bounds or (0, max(positions, default=-1) + 1)
    target = (end - start + 23) // 24
    intervals = [1000, 2000, 5000, 10000, 15000, 30000, 60000, 120000, 300000, 600000, 1800000, 3600000]
    step = next((i for i in intervals if i >= target), target)
    bins = [0] * ((end - start + step - 1) // step)
    for position in positions:
        if start <= position < end:
            bins[(position - start) // step] += 1
    return {
        "startMs": start,
        "endMs": max(1, end),
        "bucketMs": step,
        "counts": bins,
        "omitted": len(bullets) - sum(bins),
        "knownRange": bounds is not None,
    }


def _seconds(ms):
    return f"{ms // 1000}.{ms % 1000:03}".rstrip("0").rstrip(".")


def playback_text(trend: dict) -> str:
    counts, step = trend["counts"], trend["bucketMs"]
    missing = trend["omitted"]
    start, end = trend["startMs"], trend["endMs"]
    if trend["knownRange"]:
        label = f"播放范围 {_seconds(start)}～{_seconds(end)} 秒（不含终点），位置未知或范围外"
    else:
        label = "位置未知"
    if not any(counts):
        return f"{label} {missing} 条。缺少范围内的可靠播放位置，无法定位弹幕高峰。"
    peak = max(counts)
    leaders = [i for i, count in enumerate(counts) if count == peak]
    intervals = "、".join(
        f"{_seconds(start + i * step)}～{_seconds(min(end, start + (i + 1) * step))}" for i in leaders
    )
    note = ""
    if not trend["knownRange"] and leaders[-1] == len(counts) - 1 and end % step:
        # Keep the existing chat label for the nominal bin. The last observation is not a duration.
        left = start + leaders[-1] * step
        note = (
            f"末段按 {_seconds(left)}～{_seconds(left + step)} 秒分组，"
            f"最后一条记录在 {_seconds(end - 1)} 秒，未取得视频时长。"
        )
    return (
        f"共 {sum(counts) + missing} 条弹幕，{label} {missing} 条。"
        f"按 {_seconds(step)} 秒分段，范围内的 {sum(counts)} 条全部计入。"
        f"最密集的播放区间为 {intervals} 秒，每段 {peak} 条，区间不含终点。"
        f"{note}观众反应可能有延迟，不能仅凭弹幕密度判断片段内容。"
    )


def audience_sample(rows):
    eligible = list(Materials(rows).eligible.values())
    examples = [{"id": row.id, "text": row.text[:120]} for row in eligible[:3]]
    text = (
        "仅凭这些留言，无法判断全体观众对视频的喜好。主动留言的观众并非随机样本，"
        "同一人也可能多次发言。未发言观众的态度未知。"
        f"本次快照有 {len(eligible)} 条可分析的观众留言，只能说明这些留言表达了什么。"
    )
    for item in examples:
        text += f"\n{item['id']}「{item['text']}」"
    return text, {"eligible": len(eligible), "examples": examples, "populationInference": False}


def clip_answer(rows, start, end, video, suggestions):
    """Cite only in-window danmaku and observed frames. Temporal proximity does not prove intent."""
    bullets = [u for u in rows if u.source == "DANMAKU" and not u.author]
    located = [u for u in bullets if u.playbackMs is not None and start <= u.playbackMs < end]
    missing = sum(u.playbackMs is None for u in bullets)
    data = {
        "startMs": start,
        "endMs": end,
        "located": len(located),
        "unknownPosition": missing,
        "videoDetails": video,
        "references": [],
    }
    text = (
        f"播放区间 {start / 1000:g}～{end / 1000:g} 秒（不含终点），有 {len(located)} 条观众弹幕。"
        f"另有 {missing} 条位置未知，无法归入该片段。"
    )
    if not located:
        return text + "没有可定位的弹幕，无法核实观众在回应什么。", data
    if not video or not video["moments"]:
        text += "未获得可靠的邻近画面，无法核实弹幕与画面的关系。"
    text += "观众反应可能有延迟，邻近画面无法证实留言的原因。"
    if suggestions:
        materials = Materials(located)
        choices = [
            (materials.eligible[topic.members[0]], topic.recommendation)
            for topic in materials.rule_topics()[:2]
        ]
        if len(choices) < 2:
            text += "有依据的改进方向不足两条。"
    else:
        text += "没有唯一指定的弹幕，只列距离区间终点最近的候选，不能确定这条弹幕在吐槽哪一帧。"
        choices = [(u, None) for u in sorted(located, key=lambda u: -u.playbackMs)[:3]]
    for row, recommendation in choices:
        ref = {"id": row.id, "text": row.text[:120], "playbackMs": row.playbackMs}
        text += f"\n{row.id} · {row.playbackMs / 1000:g} 秒「{ref['text']}」"
        if video and video["moments"]:
            frame = min(video["moments"], key=lambda item: abs(item["atMs"] - row.playbackMs))
            ref["frameMs"] = frame["atMs"]
            text += f"。邻近采样画面（{frame['atMs'] / 1000:g} 秒）{frame['observation']}"
        if recommendation:
            ref["recommendation"] = recommendation
            text += f"\n建议（待验证）{recommendation}"
        data["references"].append(ref)
    return text, data


def build_report(
    job: dict, rows: list[Unit], receipt: Receipt, materials: Materials, proposals: list[Proposal]
) -> dict:
    topics, confirmed = materials.confirm(proposals, job.get("confirmed"))
    eligible = list(materials.eligible.values())
    counts, request = receipt.counts, job["request"]
    total = len(rows)
    audience = total - counts.authorComments - counts.authorDanmaku
    comments = sum(u.source == "COMMENT" for u in eligible)
    method = {
        "analysis_mode": job["mode"],
        "protocol": job.get("analysis", "single"),
        "statistics_available": True,
        "likes_available": sum(u.likeCount is not None for u in eligible),
        "quality_excluded_records": 0,
        "rerank_degraded": (job.get("selection") or {}).get("rerank_degraded", False),
        "reused_steps": sum(step["reused"] for step in job.get("steps", {}).values()),
        "verified_steps": len(job.get("steps", {})),
        "corrections": len(job.get("corrections", [])),
        "selection": job.get("selection"),
        "degraded_reason": job.get("degraded_reason"),
        "raw_comments": counts.comments,
        "raw_danmaku": counts.danmaku,
        "raw_unique_audience": counts.uniqueAudience,
        "raw_audience": audience,
        "raw": total,
        "eligible": len(eligible),
        "eligible_comments": comments,
        "eligible_danmaku": len(eligible) - comments,
        "exclusions": dict(materials.exclusions),
        "confirmed_records": len(confirmed),
        "topics": len(topics),
        "unclassified": len(eligible) - len(confirmed),
        "interpretation": "仅统计有原文证据的主题成员，未归类反馈仍保存在快照中。建议需要创作者核实。",
    }
    if job["mode"] == "REPRESENTATIVE_LLM":
        selection = job["selection"]
        method["interpretation"] += (
            f"共 {len(materials.members)} 组原文，筛选 {selection['screened']} 组，"
            f"其中 {selection['representatives']} 组作为代表材料。"
            "选材受点赞、重复次数、时间和预算影响，存在样本偏差，不能据此推断全量占比。"
        )
    titles = "、".join(t["title"] for t in topics)
    summary = (
        f"收到 {counts.comments} 条评论、{counts.danmaku} 条弹幕，"
        f"其中有效反馈 {len(eligible)} 条，归入主题的原文 {len(confirmed)} 条。"
        + (f"主要涉及{titles}。" if titles else "样本较少，暂未形成明确主题。")
    )
    if not eligible:
        summary += "没有可归纳的观众反馈，不能推断观众喜好。画面观察不能代表观众意见。"
    points = job.get("overall_summary") if topics else None
    if points:
        summary = " ".join(points)
    daily = Counter(u.createdAt.astimezone(SHANGHAI).date().isoformat() for u in rows)
    words = Counter()
    for unit in eligible:
        terms = re.findall(
            r"字幕|画面|音量|声音|配乐|建议|希望|语速|节奏|源码|示例|[a-z]{3,24}", unit.text.lower()
        )
        words.update(sorted(set(terms)))
    remaining = ranked([u for u in eligible if u.id not in confirmed])[:3]
    video = job.get("video")
    scope = {
        "video_id": str(request["videoId"]),
        "sources": request["sources"],
        "timezone": "Asia/Shanghai",
        "start": request["start"],
        "end": request["end"],
        "grounding": "VIDEO_GROUNDED" if video else "FEEDBACK_ONLY",
    }
    if job.get("confirmed_from") or job.get("feedback_only"):
        scope["feedback_only_confirmed"] = True
    if job.get("focus"):
        scope["report_focus"] = job["focus"]
    if job.get("video_fallback_reason"):
        scope["video_fallback_reason"] = job["video_fallback_reason"]
    return {
        "schemaVersion": "feedback-report-json-v1",
        "title": "观众反馈报告" if topics else "观众反馈简报",
        "summary": summary,
        "topics": topics,
        "otherTopics": [],
        "method": method,
        "scope": scope,
        "dataAsOf": receipt.dataAsOf.isoformat(),
        "daily": dict(sorted(daily.items())),
        "playback": playback(rows, job, expected=counts.danmaku) if "DANMAKU" in request["sources"] else None,
        "videoSummary": video["summary"] if video else None,
        "videoCoverage": video["coverage"] if video else None,
        "videoDetails": video,
        "keywords": [{"word": word, "records": count} for word, count in words.most_common(16)],
        "unclassifiedExamples": [materials.representative(u) for u in remaining],
        "overallSummary": points or [summary],
        "originalSearchPool": [],
        "demo": job["demo"],
    }


_STYLES = """
body{margin:0 auto;padding:2rem 5%;max-width:48rem;background:#fafbf8;color:#182e2a;
font:16px/1.75 system-ui,sans-serif;overflow-wrap:anywhere}
h1,h2{line-height:1.4}h2{font-size:1.15rem;margin:0 0 .4rem}
small,footer{color:#48615c}article{padding:1.25rem;margin:1rem 0;background:white;border:1px solid #d6e4de;
border-radius:.6rem}blockquote{margin:.75rem 0 0;padding-left:1rem;border-left:3px solid #39967e}
"""


def _quotes(reps: list[dict]) -> str:
    content = []
    for rep in reps:
        position = rep["playbackMs"]
        label = rep["id"] + (" · 评论" if rep["source"] == "COMMENT" else " · 弹幕")
        if position is not None:
            label += f" · {position / 1000:g} 秒"
        label += " · 赞数未知" if rep["likes"] is None else f" · {rep['likes']} 赞"
        text = rep["text"] + ("…" if rep["excerpt"] else "")
        content.append(f"<blockquote>{escape(text)}<br><small>{escape(label)}</small></blockquote>")
    return "".join(content)


HTML_BYTES = 256 * 1024


def _body(report: dict, *, images: bool) -> str:
    method, scope = report["method"], report["scope"]
    title = ("【模拟数据】" if report["demo"] else "") + report["title"]
    mode = {
        "DIRECT_LLM": "模型归纳",
        "NO_FEEDBACK": "无可分析的观众留言，未调用主题模型",
        "KEYWORDS": "关键词规则归类",
        "BATCH_LLM": "模型分批归纳与分层合并",
        "REPRESENTATIVE_LLM": "向量筛选与模型归纳，仅反映所选样本",
    }[method["analysis_mode"]]
    if method["degraded_reason"] == "VECTOR_INDEX_UNAVAILABLE":
        mode += "（向量索引不可用，未进行模型归纳）"
    elif method["degraded_reason"]:
        mode += "（超出直读预算，未进行模型归纳）"
    if (method.get("selection") or {}).get("neighbor_degraded"):
        mode += "（近邻索引不可用，按本次快照的向量分组）"
    if (method.get("selection") or {}).get("rerank_degraded"):
        mode += "（部分重排不可用，已按原序选取）"
    pieces = [
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>{escape(title)}</title><style>{_STYLES}</style></head><body>",
        f"<small>视频 {escape(scope['video_id'])} · {mode}</small><h1>{escape(title)}</h1>",
        f"<p>{escape(report['summary'])}</p>",
        f"<small>发布时间（上海） {escape(scope['start'])} 至 {escape(scope['end'])}，不含终点</small>",
    ]
    if report["playback"]:
        pieces.append(f"<p>{escape(playback_text(report['playback']))}</p>")
    if report["videoSummary"]:
        pieces.append(f"<article><h2>视频抽样概览</h2>{escape(report['videoSummary'])}</article>")
        if images:
            for frame in report["videoDetails"].get("peakFrames", []):
                pieces.append(picture_html(frame, "弹幕密集时段采样"))
    if scope.get("feedback_only_confirmed"):
        pieces.append("<p>已按你的确认仅分析本次留言快照，未用视频画面推断观众意图。</p>")
    elif "video_fallback_reason" in scope:
        pieces.append("<p>视频分析暂不可用，以下仅依据观众留言。</p>")
    for topic in report["topics"]:
        pieces.extend(
            [
                f"<article><h2>{escape(topic['title'])}</h2>",
                f"<small>{topic['commentCount']} 条评论 · {topic['danmakuCount']} 条弹幕</small>",
                f"<p>{escape(topic['observation'])}</p>",
                f"<p>画面对照 · {escape(topic['videoComparison'])}</p>"
                if topic.get("videoComparison")
                else "",
                picture_html(topic.get("picture"), topic.get("pictureCaption", "")) if images else "",
                _quotes(topic["representatives"]),
                f"<p>{escape(topic['recommendation'])}</p>",
                f"<p>回复草稿 · {escape(topic['replyDraft'])}</p>" if topic.get("replyDraft") else "",
                "</article>",
            ]
        )
    if examples := report["unclassifiedExamples"]:
        pieces.append(f"<article><h2>未归类原文摘选</h2>{_quotes(examples)}</article>")
    return "".join(pieces)


def _pool(rows, budget: int, count: int, *, excerpt=False) -> str | None:
    """Script-free browser search. Never allocate a second full escaped snapshot."""
    total = len(rows)
    if not total:
        return "" if budget >= 0 else None
    label = f"抽样摘录 {count}/{total} 条，完整原文见授权 JSON 报告" if excerpt else f"全部 {total} 条"
    head = f"<details open><summary>原文检索 · {label}（使用浏览器查找）</summary><ol>"
    tail = "</ol></details>"
    budget -= len((head + tail).encode())
    pieces = [head]
    for index in range(count):
        # Keep both ends of the frozen order when subsampling.
        row = rows[index * (total - 1) // max(1, count - 1)]
        key, text = (row.id, row.text) if isinstance(row, Unit) else (row["id"], row["text"])
        if excerpt and len(text) > 120:
            text = text[:120] + "…"
        item = f"<li>{escape(key)} · {escape(text)}</li>"
        budget -= len(item.encode())
        if budget < 0:
            return None
        pieces.append(item)
    return "".join(pieces) + tail


def render(report: dict, rows: list[Unit] | None = None) -> str:
    """Bound the HTML independently of the immutable report and its authorized JSON pool."""
    if rows is None:
        rows = report.get("originalSearchPool") or []
    tail = f"<footer>{escape(report['method']['interpretation'])}</footer></body></html>"
    body = _body(report, images=True)
    available = HTML_BYTES - len(tail.encode())
    room = available - len(body.encode())
    if (pool := _pool(rows, room, len(rows))) is not None:
        return body + pool + tail
    if "<img " in body:
        body = _body(report, images=False)
        room = available - len(body.encode())
        note = "<small>为控制文件大小，已省略配图。</small>"
        if room >= len(note.encode()):
            body += note
            room -= len(note.encode())
        if (pool := _pool(rows, room, len(rows))) is not None:
            return body + pool + tail
    if room < 0:
        raise AgentError("ARTIFACT_TOO_LARGE")
    count = min(1024, len(rows))
    while count:
        if (pool := _pool(rows, room, count, excerpt=True)) is not None:
            return body + pool + tail
        count //= 2
    return body + tail
