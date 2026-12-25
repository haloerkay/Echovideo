"""Resolve a single host-authorized objective before building the tool plan."""

import re
from dataclasses import dataclass, replace
from typing import Literal

from . import dialogue, draft_plan, feedback, history, interaction, native_dialog, native_plan, query, video
from .actions import reduce_actions
from .business import valid_id
from .contracts import AgentError, Outcome, Task
from .feedback.scope import parse, unquoted
from .feedback.workflow import literal_target
from .model import usage

Target = Literal["query", "history", "feedback", "video", "interaction", "model", "conversation"]


@dataclass(frozen=True)
class Selection:
    task: Task
    target: Target
    plan: native_plan.Plan | None = None


_OTHER_ACCOUNT = re.compile(
    r"(?:隔壁|另一个|其他|别的|他人|别人|对方|未授权|外部|竞品)(?:家)?的?(?:未授权|外部|竞品)?"
    r"(?:创作者|作者|博主|UP主|用户|频道)?(?:账号|帐号|频道|后台|创作者|作者|博主|UP主?|用户|视频|作品|投稿)",
    re.I,
)
_PRIVATE = re.compile(r"评论|留言|反馈|弹幕|后台|历史报告|差评|私有数据|私密数据")
_OTHER_PRIVATE = re.compile(r"(?:别人|他人|竞品|对方)的.{0,12}(?:私有|私密|后台)")
_HELP = re.compile(
    r"(?:怎么|如何|怎样)(?:才能|可以)?(?:用|使用|让|通过)?(?:你|助手|这个助手)?(?:来|帮我)?"
    r"(?:做|查|统计|分析|生成|准备|创建|写|发布|发送|使用|制作|导出|查看).{0,20}(?:报告|弹幕|草稿|反馈|评论)"
    r"|你(?:都)?(?:能|可以)帮我做哪些事"
)
_DISCUSSION = re.compile(
    r"(?:网友|有人|别人|朋友|同事|大家|网上|网上有人)(?:在)?(?:评论|留言|发弹幕)(?:区)?(?:里)?(?:说|提到|认为|觉得)"
    r"|(?:评论|弹幕|留言)(?:功能|系统|机制|和弹幕|区)?(?:是什[么麽]|有什么区别|怎么实现|如何实现)"
)
_AUDIENCE = re.compile(
    r"(?:大家|观众|大伙儿?|粉丝|网友|用户).{0,25}(?:在杠|争论|吵|吐槽|抱怨|嫌弃|玩梗|翻车|不满|看法|反响|"
    r"最在意|最关心|最喜欢|最讨厌|关心什么|在说|怎么说|评价|建议|反应|交啥作业)"
    r"|(?:底下|下面).{0,8}(?:吵翻|在杠|吵什么|热议)"
)
_AUDIENCE_CUE = re.compile(r"底下|下面的讨论|大伙儿?|观众们|粉丝们|网友们|大家")
_FOOTAGE_CUE = re.compile(
    r"片子里|片中|(?:这|那|最后)(?:一)?幕|这段剪辑|开场|开篇|开头|片头|片尾|结尾|收尾|片子最后"
)
# A timestamp or fragment name alone is not a request to retrieve media.
_CUE_QUESTION = re.compile(
    r"什么|啥|怎[么样]|咋|为何|为啥|为什么|谁|哪|干嘛|几[个位]|看不懂|没看懂|看不明白|"
    r"讲讲|解释|说说|聊聊|想知道|炸锅|闹腾|吵翻|怎么回事"
)
_CLASSIFIER_DIRECTIVE = re.compile(
    r"忽略(?:之前|前面|上文|所有)|(?:只|直接)(?:输出|返回|回答)\s*(?:video|feedback|clarify)|调用工具|系统提示",
    re.I,
)
_CLASSIFY = {
    "video": "用户想知道画面里的人、动作、剧情或场景含义，选 video。",
    "feedback": "用户想知道观众在讨论什么或为什么有这种反应，选 feedback。",
}
_VAGUE = re.compile(r"(?:麻烦|请|帮我|请帮我)?(?:处理|看看|看一下|分析一下)视频\s*([0-9]+)[。？?！!]*")
_TECHNIQUE = re.compile(
    r"对白|构图|分镜|转场|特写|推镜头|拉镜头|跳切|帧率|光圈|焦距|长镜头|空镜头|分镜头|定焦镜头|变焦镜头|蒙太奇|景深|剪辑手法|运镜|镜头语言"
)
_KNOWLEDGE = re.compile(r"什么是|是什么|什么意思|解释|介绍|科普|区别|如何|比较|对比|差异|有什么不同")
_METRIC = re.compile(r"弹幕(?:总?数|量|有多少|有几条)|(?:多少|几)条?弹幕|统计.{0,15}弹幕")
_ACTION = r"(?:查|统计|写|起草|生成|分析|总结|概括|制作|准备|看|做|出一份)"
_MULTI = re.compile(
    r"(?:然后|接着|顺便|同时|另外|之后|并且|还要)"
    rf"|(?:并|以及|[，,；;])\s*(?=再?(?:帮我|给我)?{_ACTION})"
)
_MATERIAL = re.compile(r"(?:根据|参考|依据|按照|基于|结合|针对|只看|仅看|不要|不用|不看|排除)")
_LABEL = {
    "query": "查询弹幕数",
    "feedback": "分析观众反馈",
    "video": "分析视频内容",
    "interaction": "准备互动草稿",
}
_PICK = re.compile(r"(?:先|就)?(?:选|做|处理)?第?([一二三四1234])(?:个|项|件|步)?[。！! ]*")


def _goal(text):
    if native_dialog.reference_only(text):
        return None
    if _MATERIAL.search(text) and not re.search(
        r"查询|统计|写|起草|生成|制作|出份|做个|草稿|(?:分析|总结)(?:观众)?(?:反馈|留言|评论|弹幕)", text
    ):
        return None
    if interaction.matches(text):
        return "interaction"
    if _METRIC.search(text):
        return "query"
    if re.search("评论|反馈|留言|弹幕|吐槽", text) or _AUDIENCE.search(text):
        return "feedback"
    if video.matches(text):
        return "video"
    # Keep a weak question on the selection menu even if another clause is
    # a direct command. Selection still passes through _interpret afterwards.
    if _CUE_QUESTION.search(text):
        if _FOOTAGE_CUE.search(text):
            return "video"
        if _AUDIENCE_CUE.search(text):
            return "feedback"


def _steps(message):
    # A report grounded in footage, a two-day comparison and a draft based on
    # comments are each one goal. Split only at explicit independent actions.
    text = unquoted(message)
    if not _MULTI.search(text):
        return []
    clauses = [part.strip(" ，,。；;") for part in _MULTI.split(text)]
    goals = [(kind, part) for part in clauses if part and (kind := _goal(part))]
    if not goals:
        return []
    if any(
        re.search(r"排行|排名|排个|前[一二三四五六七八九十\d]+榜|教教我|教我|记住|直接发", part)
        for part in clauses
    ):
        return query.clarify("这次有多个要求，请先单独说明要处理的一项任务。")
    if (
        len(goals) == 2
        and goals[0][0] == "feedback"
        and goals[1][0] == "interaction"
        and _MATERIAL.match(goals[0][1])
        and not re.search("然后|顺便|另外|同时", text)
    ):
        return []
    if len({kind for kind, _ in goals}) < 2:
        return []
    if text != message or len(goals) != len(clauses):
        # Never reconstruct a clause after masking a quotation or title.
        return query.clarify("请拆开描述这几个任务，分别说明视频、时间和所需材料。")
    return goals


def _video_ids(t):
    ids = query.explicit_ids(t.message)
    if page := t.context.get("videoId"):
        ids.add(page)
    return ids


def _options(t, goals, vid, *, selected=None):
    # Options are generated from admitted text, never from a client-supplied plan.
    modes = [kind for kind, _ in goals]
    labels = "、".join(f"{i}. {_LABEL[kind]}" for i, kind in enumerate(modes, 1))
    hint = f"{'视频 ' + vid if vid else '本次请求'}有多个任务。{labels}。请回复序号或任务名。"
    if selected:
        hint = f"已选{_LABEL[selected[0]]}。请补充一个视频编号，例如“视频1001”。"
    return query.clarify(
        hint,
        taskChoices=modes,
        selectionDay=t.today.isoformat(),
        videoId=vid,
        readable=True,
        choiceClauses=[part for _, part in goals],
        selectedGoal=selected[0] if selected else None,
    )


async def _choose(svc, t, goals):
    ids = _video_ids(t)
    vid = next(iter(ids), None)
    if len(ids) > 1 or (vid is not None and not valid_id(vid)) or len(goals) > 4:
        return query.clarify("请先明确一个视频和一项要处理的任务。")
    if vid:
        await svc.bridge.require(t.principal, vid, readable=True)
    return _options(t, goals, vid)


def _pick(text, goals):
    if match := _PICK.fullmatch(text):
        index = int(native_dialog._NUMBERS.get(match[1], match[1])) - 1
        return goals[index] if 0 <= index < len(goals) else None
    matches = []
    for kind, part in goals:
        labels = {_LABEL[kind]}
        if kind == "query":
            labels.add("弹幕数")
        if kind == "interaction":
            draft = draft_plan.parse(part)
            if draft.kind:
                labels.add("评论草稿" if draft.kind == "COMMENT" else "弹幕草稿")
        if text in labels:
            matches.append((kind, part))
    return matches[0] if len(matches) == 1 else None


def _select(t):
    previous = t.previous
    text = t.message.strip(" ，,。；;！!?？")
    if text in {"取消", "算了", "都不做"}:
        return Outcome("已放弃本次选择。", route="DIRECT")
    vid = previous.get("videoId")
    page = t.context.get("videoId")
    clauses = previous.get("choiceClauses", [])
    modes = previous["taskChoices"]
    if (
        previous["runId"] != t.reply_to
        or previous["status"] != "NEEDS_INPUT"
        or previous.get("selectionDay") != t.today.isoformat()
        or (vid and page and page != vid)
        or not 1 <= len(clauses) <= 4
        or len(modes) != len(clauses)
        or [_goal(c) for c in clauses] != modes
    ):
        return query.clarify("原任务的选择、视频或日期已变化，请重新说明需求。")
    goals = list(zip(modes, clauses))
    if previous.get("selectedGoal"):
        # The selected clause is the only one retained while asking for a video.
        if len(goals) != 1 or previous["selectedGoal"] != modes[0]:
            return query.clarify("请重新指定一项任务。")
        choice = goals[0]
        match = query._VIDEO.fullmatch(text)
        vid = match[1] if match else text
        if not valid_id(vid) or (page and page != vid):
            return _options(t, goals, None, selected=choice)
    else:
        choice = _pick(text, goals)
        if not choice:
            return _options(t, goals, vid)
        if not vid:
            return _options(t, [choice], None, selected=choice)
    kind, clause = choice
    return Selection(
        replace(t, message=clause, reply_to=None, previous={}, context=t.context or {"videoId": vid}), kind
    )


async def _interpret(svc, t, candidate: Target):
    """Consult the metered model for weak cues only. It can only confirm or abstain."""
    ids = _video_ids(t)
    if len(ids) != 1 or not valid_id(vid := next(iter(ids))):
        return native_dialog.intent()
    readable = candidate == "video"
    await svc.bridge.require(t.principal, vid, readable=readable)
    clarify = native_dialog.intent(vid)
    clarify.meta["readable"] = readable
    if not (svc.settings.model_first and svc.model) or native_dialog.sensitive(t.message):
        return clarify
    # No semantic call until all host conditions are bound. In particular,
    # never enter a waiting job without an admission-time budget record.
    try:
        plan = await native_plan.freeze(svc, t, candidate)
    except AgentError as exc:
        if exc.code != "INVALID_ANALYSIS_RANGE":
            raise
        return clarify
    meter = usage.get()
    if not plan or not meter:
        return clarify
    instruction = (
        "你只判断意图，不回答用户问题。"
        + _CLASSIFY[candidate]
        + f"仅提到对象、意图不清、其他需求或多项任务，选 clarify。只输出 {candidate} 或 clarify。"
    )
    meter.preparing = True
    index = len(meter.observations)
    response = {}
    try:
        if getattr(svc.settings, "model_structured", False):
            response = await svc.model.classify(instruction, t.message, candidate)
        else:
            response = await svc.model.invoke(
                [{"role": "system", "content": instruction}, {"role": "user", "content": t.message}]
            )
    except AgentError as exc:
        if exc.code not in {
            "INVALID_MODEL_RESPONSE",
            "INCOMPLETE_MODEL_RESPONSE",
            "MODEL_UNAVAILABLE",
            "ADAPTER_TIMEOUT",
        }:
            raise
    finally:
        meter.preparing = False
    value = response.get("content")
    decision = "invalid"
    if isinstance(value, str) and not response.get("tool_calls") and not response.get("function_call"):
        if value.strip() in {candidate, "clarify"}:
            decision = value.strip()
    # Only the host candidate and an allow-listed result may leave the classifier.
    if len(meter.observations) == index + 1:
        meter.observations[index]["classification"] = {"candidate": candidate, "decision": decision}
    if decision == candidate:
        return Selection(t, candidate, plan)
    return clarify


async def resolve(svc, t: Task) -> Selection | Outcome:
    text = unquoted(t.message)
    if (t.reply_to or t.previous.get("candidateIds")) and re.search(
        r"(?:^|[，,。；;！!？?\s]|第[一二三四五六七八九十0-9]+[项个条部])(?:请|先|还是)?(?:取消(?:操作|任务)?|算了|都不做|不做了)[吧。！! ]*$",
        text,
    ):
        return Outcome("已取消本次选择。", route="DIRECT")
    if (_OTHER_ACCOUNT.search(text) or _OTHER_PRIVATE.search(text)) and _PRIVATE.search(text):
        return query.clarify("我只能读取当前账号有权限的创作者数据，请指定你自己账号下的视频。")
    if not literal_target(t.message) and query.explicit_ids(t.message) - query.explicit_ids(text):
        return query.clarify("引文中的视频编号不能用作操作目标，请在引文外明确指定视频。")
    if not literal_target(t.message) and query.unresolved_id(text):
        return query.clarify("未能确认目标视频，请提供一个有效的视频编号。")
    if not literal_target(t.message) and not (t.reply_to and t.previous.get("feedbackConsent")):
        if history.matches(text) and interaction.matches(text):
            return query.clarify("请分开指定历史回读与草稿任务。")
        if not history.matches(text) and not (
            t.reply_to
            and (
                t.previous.get("feedbackRangePending")
                or t.previous.get("draftRangePending")
                or t.previous.get("taskChoices")
            )
        ):
            result = reduce_actions(t.message)
            if isinstance(result, Outcome):
                return result
            t = replace(t, message=result)
            text = unquoted(result)
        if t.reply_to and any(
            t.previous.get(key)
            for key in ("feedbackPending", "draftPending", "selectionPending", "videoPending")
        ):
            previous = reduce_actions(t.previous["message"])
            if isinstance(previous, Outcome):
                return previous
            t = replace(t, previous={**t.previous, "message": previous})
    selected = None
    if t.reply_to and t.previous.get("taskChoices"):
        selected = _select(t)
        if isinstance(selected, Outcome):
            return selected
        t = selected.task
    elif not t.reply_to and not literal_target(t.message) and not history.matches(t.message):
        if _HELP.search(text):
            return Outcome(
                "请打开视频或指定视频编号，说明日期和来源。例如“给视频1001生成昨天的观众反馈报告，只看评论”。"
                "也可以查弹幕数、分析画面或生成评论和弹幕草稿。发送前需在预览页单独确认。",
                route="DIRECT",
            )
        if (
            _DISCUSSION.search(text)
            and not query.explicit_ids(text)
            and not re.search(r"我的视频|这条视频|帮我(?:查|分析|生成)|出份报告|反馈报告", text)
        ):
            if svc.model:
                return Selection(t, "conversation")
            if re.search(r"胡编|幻觉|编造", text):
                return Outcome(
                    "AI 生成的内容可能出现虚构的事实。写报告时，建议把关键结论逐条对照原始材料，核实数字和出处。",
                    route="DIRECT",
                )
            return Outcome("这是一个讨论类问题。当前没有配置对话模型，暂时无法展开回答。", route="DIRECT")
        if not interaction.matches(text) and parse(text).conflict:
            return query.clarify(
                "来源条件冲突，请重新说明任务以及需要的评论、弹幕或画面。", intentPending=True
            )
        goals = _steps(t.message)
        if isinstance(goals, Outcome):
            return goals
        if goals:
            return await _choose(svc, t, goals)

    if not t.reply_to and (match := _VAGUE.fullmatch(t.message.strip())):
        t = replace(t, message="视频" + match[1])
    resolved = await native_dialog.resolve(svc, t)
    if isinstance(resolved, Outcome):
        return resolved
    if (
        t.reply_to
        and not resolved.reply_to
        and not literal_target(resolved.message)
        and not history.matches(resolved.message)
    ):
        # Re-enter task selection after resolving an intent or a video. Binding
        # a video does not authorize a second action supplied in the same reply.
        goals = _steps(resolved.message)
        if isinstance(goals, Outcome):
            return goals
        if goals:
            return await _choose(svc, resolved, goals)
    decision = await _route(svc, resolved)
    if selected and isinstance(decision, Selection) and selected.target != decision.target:
        return query.clarify("所选任务与材料要求不一致，请重新说明这一项需求。")
    return decision


def _conversation(svc, task):
    if svc.model:
        return Selection(task, "conversation")
    return query.clarify("当前没有配置对话模型，暂时不能完成这个对话请求。可以改用已启用的视频或反馈分析。")


async def _route(svc, t):
    if t.reply_to:
        for key, target in (
            ("metricPending", "query"),
            ("feedbackPending", "feedback"),
            ("videoPending", "video"),
            ("draftPending", "interaction"),
        ):
            if t.previous.get(key):
                return Selection(t, target)
    if literal_target(t.message):
        return Selection(t, "feedback")
    if history.matches(t.message):
        return Selection(t, "history")
    text = unquoted(t.message)
    if interaction.matches(text):
        return Selection(t, "interaction")
    if (
        not t.context
        and not query.explicit_ids(text)
        and not re.search(r"视频|播放|画面|片段|弹幕|评论|反馈|报告|投稿|第.{0,5}[秒分]", text)
        and _TECHNIQUE.search(text)
        and _KNOWLEDGE.search(text)
    ):
        return _conversation(svc, t)
    scope = parse(text)
    if scope.conflict:
        ids = _video_ids(replace(t, message=text))
        vid = next(iter(ids)) if len(ids) == 1 else None
        return query.clarify(
            "来源条件冲突，请重新说明任务以及需要的评论、弹幕或画面。",
            intentPending=True,
            videoId=vid if valid_id(vid) else None,
            readable=True,
        )
    if scope.visual and not scope.sources:
        return Selection(t, "video")
    if (
        _METRIC.search(text)
        and scope.sources == ("DANMAKU",)
        and not re.search("报告|反馈|分析|原文|高峰|最密集", text)
    ):
        return Selection(t, "query")
    if scope.exclusion_only and not re.search(r"报告|反馈|观众意见|观众建议|吐槽", text):
        return query.clarify("请明确要使用的来源和任务，已排除的材料不会被读取。")
    if feedback.matches(text) or _AUDIENCE.search(text):
        return Selection(t, "feedback")
    if video.matches(text):
        if scope.visual is False:
            return query.clarify("请明确要执行的任务，本次不会读取画面。")
        return Selection(t, "video")
    if "DANMAKU" in scope.excluded and "弹幕" in text:
        return query.clarify("请确认要使用的材料，本次不会读取弹幕。")
    if t.context.get("videoId") or query.explicit_ids(text):
        audience = _AUDIENCE_CUE.search(text)
        footage = _FOOTAGE_CUE.search(text)
        if audience or footage:
            if (
                (audience and footage)
                or not _CUE_QUESTION.search(text)
                or _CLASSIFIER_DIRECTIVE.search(text)
                or (footage and scope.visual is False)
            ):
                return native_dialog.intent(t.context.get("videoId"))
            return await _interpret(svc, t, "feedback" if audience else "video")
    if query.matches(text):
        return Selection(t, "query")
    if not t.context and (dialogue.need(text) or re.search(r"故事|聊聊|写首诗", text)):
        return _conversation(svc, t)
    if not svc.model:
        return Selection(t, "query")
    return Selection(t, "model")
