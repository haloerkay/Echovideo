"""Offline protocol stimulus. No fixture, user identity, runtime objects or scoring inputs."""

import json
import re

EXTENDED_STUB = "offline-protocol-stub-extended-v3"

# Reproducible lexical cues for a bounded exercise of the wire format, not a semantic oracle.
# No provider traffic, tool invocation, access decision or production routing in this file.
_SEQUENCE = re.compile(r"然后|接着|随后|之后|最后|[，,；;]\s*再")
_CUES = (
    ("history", r"历史|回读|打开|查看.*报告|上次.*报告"),
    ("draft", r"草稿|拟[写定一两三四五六七八九十0-9]|起草"),
    ("transcript", r"转写|逐字稿|对白"),
    ("video_report", r"(?:视频内容|画面|镜头).*报告"),
    ("report", r"报告"),
    ("overview", r"(?:弹幕|数量).*(?:过去|近[一两三四五六七八九十0-9]|最近|参与)|(?:最近|过去|一周).*弹幕"),
    ("metric", r"弹幕.*(?:数量?|条|量|计数)|(?:统计|多少|几条).*弹幕"),
    ("feedback", r"观众|反馈|评论|弹幕"),
    ("catalog", r"投稿|目录|标题|列表|搜|翻页|一页|作品"),
    ("video", r"片段|画面|镜头|播放|秒|分钟|概览"),
)
_FOLLOW = re.compile(r"换|刚才|同一|上一|上次|那|前天|昨天|改|继续|前一")
_CATALOG = re.compile(r"我(?:的|发布的|上传的|发的)(?:所有|全部)?视频|列出.*视频|[上下一]页")
_DATE_FOLLOW = re.compile(
    r"昨日|前日|昨儿|今儿|往前|往后|再早|隔天|挪|上一个|同日|同天|同样|照旧|相同|切到|切至"
    r"|(?:最早|最初|第一|头一).{0,8}(?:日期|视频|哪天)"
)
_PAIRED_MEDIA = re.compile(
    r"(转写|逐字稿|对白|画面|镜头)\s*(?:和|及|与|、|以及)\s*(转写|逐字稿|对白|画面|镜头)"
)
_AMBIGUOUS = re.compile(r"要么|还是.*(?:不确定|没想好)|只想做一|先问|让我选|暂时不|哪一")
_WRITTEN = re.compile(r"评论|留言|热评|弹幕|观众|反馈|吐槽|粉丝")
_VISUAL = re.compile(
    r"视频内容|内容报告|画面|镜头|片段|开场|出镜|剧情|视频概览|全片|完整视频|整[段条部]视频|同一(?:个)?区间"
)
_REPORT = re.compile(r"报告|简报|报表")
_NO_REPORT = re.compile(
    r"(?:不要|不用|无需|不必|别|不)(?:再)?(?:生成|做|出|写|创建)?(?:反馈|分析)?(?:报告|简报|报表)"
)
_PREVIOUS = re.compile(r"历史|回读|打开|查看|上次|上轮|之前|刚才|刚刚|前一")
_DRAFT = re.compile(r"(?:起草|拟|(?<!转)写|准备).{0,16}(?:评论|弹幕)")
_QUALITATIVE = re.compile(r"反馈|吐槽|意见|留言|热评|情绪|态度|建议|主题|说了什么|评价|观点|看法|弹幕内容")


def _action(clause):
    return next((name for name, cue in _CUES if re.search(cue, clause)), None)


def _extended_action(clause):
    """Disambiguate the requested output from its sources, independent of word order."""
    text = _NO_REPORT.sub("", clause)
    if "草稿" in text:
        return "draft"
    if _REPORT.search(text):
        if _PREVIOUS.search(text):
            return "history"
        if _WRITTEN.search(text):
            return "report"
        if _VISUAL.search(text):
            return "video_report"
        return "report"
    if _DRAFT.search(text):
        return "draft"
    if _WRITTEN.search(text) and _QUALITATIVE.search(text):
        return "feedback"
    if action := _action(text):
        return action
    if _CATALOG.search(text):
        return "catalog"
    if _VISUAL.search(text):
        return "video"


def message(prep, *, extended=False):
    """Keep the round-two lexical policy as the default compiler comparison."""
    facts = {f.ref: f.value for f in prep.facts}
    proposal = propose(facts, prep.candidates.intents, extended=extended)
    return {"role": "assistant", "content": json.dumps(proposal, ensure_ascii=False)}


def propose(facts, candidates, *, extended):
    """Only inspect visible, non-quoted facts. Never use the expected case or a previous answer."""
    text = facts.get("message", "")
    actions = []
    if not _AMBIGUOUS.search(text):
        for part in _SEQUENCE.split(text):
            action = _extended_action(part) if extended else _action(part)
            # A shared playback interval may have two requested outputs. Do not
            # infer a second step from supporting material for a report or draft.
            if extended and action in {"transcript", "video"} and (pair := _PAIRED_MEDIA.search(part)):
                media = [_action(noun) for noun in pair.groups()]
                if len(set(media)) == 2:
                    actions.extend(media)
                    continue
            # Two explicitly sequenced goals can use the same action. Keep both
            # on the execution path so a compound request cannot become a single read.
            if action and (extended or action not in actions):
                actions.append(action)
        if not actions and _FOLLOW.search(text) and facts.get("history_kind"):
            actions.append(facts["history_kind"])
        if (
            extended
            and not actions
            and facts.get("history_kind") == "metric"
            and (facts.get("date_mentions") or _DATE_FOLLOW.search(text))
        ):
            actions.append("metric")
    candidates = set(candidates)
    if (
        len(actions) > (3 if extended else 4)
        or not set(actions) <= candidates
        or set(actions) & {"clarify", "compound"}
    ):
        actions = []
    if len(actions) > 1 and "compound" not in candidates:
        actions = []
    intent = "compound" if len(actions) > 1 else actions[0] if actions else "clarify"
    steps = []
    for n, action in enumerate(actions, 1):
        refs = [name for name in ("message", "today", "video", "page_video") if name in facts]
        if not ({"video", "page_video"} & facts.keys()) and "history_video" in facts:
            refs.append("history_video")
        count = None
        if extended and action == "metric" and facts.get("history_kind") == "metric":
            refs.extend(key for key in ("history_kind", "history_date") if key in facts)
        if extended and action == "draft" and actions.count("draft") == 1:
            if "kind" in facts:
                refs.append("kind")
            if re.fullmatch(r"[1-9]|10", str(facts.get("count", ""))):
                count = int(facts["count"])
                refs.append("count")
        steps.append(
            dict(
                id=f"s{n}",
                action=action,
                depends_on=[f"s{n - 1}"] if n > 1 else [],
                fact_refs=refs,
                count=count,
            )
        )
    return dict(
        version="plan-v1",
        intent=intent,
        alternatives=[],
        steps=steps,
        needs_clarification=not actions,
        reason="none" if actions else "ambiguous",
        missing=[],
    )
