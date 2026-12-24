"""Private, script-free HTML and creator-only JSON views of the same report."""

import re
from collections import Counter
from html import escape

from ..contracts import AgentError
from .materials import Materials, Proposal
from .reading import original, ranked
from .snapshot import SHANGHAI, Receipt, Unit

CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"


def playback(rows: list[Unit]) -> dict:
    bullets = [u for u in rows if u.source == "DANMAKU"]
    positions = [u.playbackMs for u in bullets if u.playbackMs is not None]
    end = max(positions, default=-1) + 1
    target = (end + 23) // 24
    intervals = [1000, 2000, 5000, 10000, 15000, 30000, 60000, 120000, 300000, 600000, 1800000, 3600000]
    step = next((i for i in intervals if i >= target), target)
    bins = [0] * ((end + step - 1) // step)
    for position in positions:
        bins[position // step] += 1
    return {
        "startMs": 0,
        "endMs": max(1, end),
        "bucketMs": step,
        "counts": bins,
        "omitted": len(bullets) - len(positions),
        "knownRange": False,
    }


def playback_text(trend: dict) -> str:
    counts, step = trend["counts"], trend["bucketMs"]
    missing = trend["omitted"]
    if not counts:
        return f"缺少可靠的播放位置，无法定位弹幕高峰。位置未知 {missing} 条。"
    i = counts.index(max(counts))
    start, end = i * step, min((i + 1) * step, trend["endMs"])
    return (
        f"共 {sum(counts) + missing} 条弹幕，位置未知 {missing} 条。"
        f"播放位置 {start / 1000:g}～{end / 1000:g} 秒有 {counts[i]} 条，位列最密集区间。"
        "观众反应可能有延迟，不能仅凭弹幕密度判断片段内容。"
    )


def build_report(
    job: dict, rows: list[Unit], receipt: Receipt, materials: Materials, proposals: list[Proposal]
) -> dict:
    topics, confirmed = materials.confirm(proposals)
    eligible = list(materials.eligible.values())
    counts, request = receipt.counts, job["request"]
    total = len(rows)
    audience = total - counts.authorComments - counts.authorDanmaku
    comments = sum(u.source == "COMMENT" for u in eligible)
    method = {
        "analysis_mode": job["mode"],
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
    titles = "、".join(t["title"] for t in topics)
    summary = (
        f"收到 {counts.comments} 条评论、{counts.danmaku} 条弹幕，"
        f"其中有效反馈 {len(eligible)} 条，归入主题的原文 {len(confirmed)} 条。"
        + (f"主要涉及{titles}。" if titles else "样本较少，暂未形成明确主题。")
    )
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
        "playback": playback(rows) if "DANMAKU" in request["sources"] else None,
        "videoSummary": video["summary"] if video else None,
        "videoCoverage": video["coverage"] if video else None,
        "videoDetails": video,
        "keywords": [{"word": word, "records": count} for word, count in words.most_common(16)],
        "unclassifiedExamples": [
            {**original(u), "text": u.text[:300], "excerpt": len(u.text) > 300} for u in remaining
        ],
        "overallSummary": [summary],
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


def render(report: dict) -> str:
    method, scope = report["method"], report["scope"]
    title = ("【模拟数据】" if report["demo"] else "") + report["title"]
    mode = {
        "DIRECT_LLM": "模型归纳",
        "KEYWORDS": "关键词规则归类",
        "REPRESENTATIVE_LLM": "向量筛选与模型归纳，仅反映所选样本",
    }[method["analysis_mode"]]
    if method["degraded_reason"]:
        mode += "（超出直读预算，未进行模型归纳）"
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
    if "video_fallback_reason" in scope:
        pieces.append("<p>视频分析暂不可用，以下仅依据观众留言。</p>")
    for topic in report["topics"]:
        pieces.extend(
            [
                f"<article><h2>{escape(topic['title'])}</h2>",
                f"<small>{topic['commentCount']} 条评论 · {topic['danmakuCount']} 条弹幕</small>",
                f"<p>{escape(topic['observation'])}</p>",
                _quotes(topic["representatives"]),
                f"<p>{escape(topic['recommendation'])}</p></article>",
            ]
        )
    if examples := report["unclassifiedExamples"]:
        pieces.append(f"<article><h2>未归类原文摘选</h2>{_quotes(examples)}</article>")
    pieces.append(f"<footer>{escape(method['interpretation'])}</footer></body></html>")
    html = "".join(pieces)
    if len(html.encode()) > 256 * 1024:
        raise AgentError("ARTIFACT_TOO_LARGE")
    return html
