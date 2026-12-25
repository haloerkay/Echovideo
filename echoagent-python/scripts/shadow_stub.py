"""Offline protocol stimulus. No fixture, user identity, runtime objects or scoring inputs."""

import json
import re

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
)
_AMBIGUOUS = re.compile(r"要么|还是.*(?:不确定|没想好)|只想做一|先问|让我选|暂时不|哪一")


def _action(clause):
    return next((name for name, cue in _CUES if re.search(cue, clause)), None)


def message(prep):
    """Keep the round-two lexical policy fixed for the compiler comparison."""
    facts = {f.ref: f.value for f in prep.facts}
    proposal = propose(facts, prep.candidates.intents, extended=False)
    return {"role": "assistant", "content": json.dumps(proposal, ensure_ascii=False)}


def propose(facts, candidates, *, extended):
    """Only inspect visible, non-quoted facts. Never use the expected case or a previous answer."""
    text = facts.get("message", "")
    actions = []
    if not _AMBIGUOUS.search(text):
        for part in _SEQUENCE.split(text):
            action = _action(part)
            if extended and not action and _CATALOG.search(part):
                action = "catalog"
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
    if len(actions) > 4 or not set(actions) <= candidates or set(actions) & {"clarify", "compound"}:
        actions = []
    if len(actions) > 1 and "compound" not in candidates:
        actions = []
    intent = "compound" if len(actions) > 1 else actions[0] if actions else "clarify"
    steps = []
    for n, action in enumerate(actions, 1):
        refs = [name for name in ("message", "today", "video", "page_video") if name in facts]
        if not ({"video", "page_video"} & facts.keys()) and "history_video" in facts:
            refs.append("history_video")
        steps.append(
            dict(
                id=f"s{n}",
                action=action,
                depends_on=[f"s{n - 1}"] if n > 1 else [],
                fact_refs=refs,
                count=None,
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
