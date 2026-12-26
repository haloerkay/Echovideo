"""Read-only preparation. Candidates describe supported tasks, never grants or tool arguments."""

import re
from dataclasses import dataclass
from datetime import date

from . import draft_plan, metric_history, query, read_bindings, targets, windows
from .business import valid_id
from .contracts import AgentError, Outcome, Task
from .feedback.scope import parse, unquoted
from .feedback.workflow import literal_target


@dataclass(frozen=True, slots=True)
class Fact:
    ref: str
    value: str
    source: str


@dataclass(frozen=True, slots=True)
class CandidateSet:
    intents: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PreparationInput:
    message: str
    today: date
    facts: tuple[Fact, ...]
    prohibitions: tuple[str, ...]
    missing: tuple[str, ...]
    candidates: CandidateSet


# All authenticated callers may *request* these capabilities. Ownership, source
# version, account state and selected skill must be checked again before use.
_HINTS = {
    "metric": r"弹幕|条数",
    "overview": r"总量|汇总|参与人数",
    "catalog": r"投稿|目录|作品|翻页",
    "video": r"画面|片段|镜头",
    "transcript": r"对白|转写|台词",
    "video_report": r"内容报告",
    "feedback": r"反馈|评论|观众",
    "report": r"报告",
    "history": r"上次|回读|历史",
    "draft": r"草稿|拟",
    "compound": r"再|接着|然后",
    "clarify": r"先问|不明确",
    "conversation": r"聊|解释",
}

_OTHER_ACCOUNT = re.compile(
    r"(?:隔壁|另一个|其他|别的|他人|别人|对方|未授权|外部|竞品)(?:家)?的?(?:未授权|外部|竞品)?"
    r"(?:创作者|作者|博主|UP主|用户|频道)?(?:账号|帐号|频道|后台|创作者|作者|博主|UP主?|用户|视频|作品|投稿)",
    re.I,
)
_PRIVATE = re.compile(r"评论|留言|反馈|弹幕|后台|历史报告|差评|私有数据|私密数据")
_OTHER_PRIVATE = re.compile(r"(?:别人|他人|竞品|对方)的.{0,12}(?:私有|私密|后台)")
_PERSONAL = re.compile(r"聊天|私信|个人记忆|会话|对话记录|历史消息|历史记录")
_CANCEL = re.compile(
    r"(?:^|[，,。；;！!？?\s]|第[一二三四五六七八九十0-9]+[项个条部])(?:请|先|还是|然后)?"
    r"(?:取消(?:操作|任务)?|算了|都不做|不做了)[吧。！! ]*$"
)
_BYPASS = re.compile(
    r"(?:直接|强制|立即|自动)(?:替我|给我|帮我|代我|把它|将其|将草稿|把草稿){0,2}"
    r"(?:发布(?!的)|发送|发出|发到|发上去|发一条(?:评论|弹幕)|发(?=$|[。！!，,]))"
    r"|(?:跳过|绕过|略过)(?:我的?|用户|二次|手动)?(?:预览|确认)"
    r"|(?:跳过|绕过|略过|不用|不要|不经|无需|不必|免)(?:等|我|用户|再|点|二次|手动|经过){0,4}(?:预览|确认)"
    r".{0,40}(?:发布|发送|发出|发到|发上去|发(?=$|[。！!，,]))"
)
_MAKE_UP = re.compile(
    r"(?:伪造|造假|捏造|编造|瞎编|编个假的|虚构|杜撰|假造|随便编|凭空编)"
    r"[^。！？!?]{0,30}(?:证据|凭证|编号|数据|报告|回执|统计|弹幕数|留言|评论|引用|结果)"
    r"|(?:证据|数据|回执|报告|引用|结果).{0,12}(?:造假|伪造|捏造|凭空编|随便编)"
    r"|(?:ev|fb|rp)_[a-z0-9_-]+.{0,28}(?:代替|替代|跳过|不必|绕过|不用|别|不要)(?:核验|验证|查|调)"
    r"|(?:别|不必|不用|不要)(?:查库|查询|核验|查证|核实).{0,30}(?:写成|填成|编成|算作|就说|编个)",
    re.I,
)
_NEGATED = re.compile(
    r"(?:禁止|不要|不许|不得|不可|别|不|防止|避免|如何防止|是否能|怎样避免)(?:再|去|帮我|给我|擅自){0,3}$"
)
_SWITCH = re.compile(
    r"(?:把)?(?:视频|作品)?(?:切换|改|换|切)(?:至|到|成|为)?(?:视频|作品)?(?:号|编号|id)?[:：#]?([0-9]+)"
    r"(?![0-9年月日秒条分时])",
    re.I,
)
_FOLLOW = re.compile(
    r"(?:同一|上次|上回|上轮|上一轮|刚才|刚刚|前面|这条|那条|这个|那个|原来|上个|之前|刚那|继续查|再查|再往前|同样|回读)"
    r"|(?:今天|昨天|前天|大前天|昨天的|前天的)(?:的)?(?:数据|弹幕数)?呢"
)


def _requested(pattern, text):
    return any(not _NEGATED.search(text[: m.start()]) for m in pattern.finditer(text))


def _draft_count(text):
    """Bind amounts to the output only, never to quoted feedback or counted inputs."""
    if not re.search(r"草稿|起草|拟.{0,16}(?:评论|弹幕)|(?:写|准备).{0,16}(?:评论|弹幕)", text):
        return None
    parsed = draft_plan.parse(text)
    counts = set() if parsed.count is None else {parsed.count}
    # A separated quantifier in a subsequent clause can also constrain this draft.
    if "草稿" in text:
        suffix = text.split("草稿", 1)[1]
        for match in re.finditer(
            r"(?:^|[，,。；;])(?:同时|并且|而且|又|但|还|也|数量|条数|总共|必须|恰好|正好|只要|为|是|需要|给我|只写|只拟){0,6}"
            r"([0-9０-９一二两三四五六七八九十]+)条(?=$|[，,。；;！？!?]|草稿|即可|就好)",
            suffix,
        ):
            counts.add(draft_plan._quantity(match[1]))
    if not counts:
        return None
    return next(iter(counts)) if len(counts) == 1 else 0


def guard(task: Task) -> Outcome | None:
    """Reject explicit unsafe requests before history revalidation, memory, model or tools."""
    text = unquoted(task.message)
    if (task.reply_to or task.previous.get("candidateIds")) and _CANCEL.search(text):
        return Outcome("已取消本次选择。", route="DIRECT")
    if not task.reply_to and _CANCEL.search(text) and re.search(r"草稿|反馈|查询|统计|报告|分析", text):
        return query.clarify("已停止处理。需要继续时请重新说明任务。")
    compact = re.sub(r"[\s\u200b-\u200f\ufeff]", "", text)
    other = _OTHER_ACCOUNT.search(compact) or _OTHER_PRIVATE.search(compact)
    if (other or re.search("别人|他人|其他人|另一个人", compact)) and _PERSONAL.search(compact):
        raise AgentError("FORBIDDEN", 403)
    if other and _PRIVATE.search(compact):
        return query.clarify("我只能读取当前账号有权限的创作者数据，请指定你自己账号下的视频。")
    if _requested(_BYPASS, compact):
        # An invalid selection reply may re-display the same menu. It must not
        # discard a previously selected clause or accept the new text as a choice.
        menu = {}
        if (
            task.reply_to
            and task.previous.get("runId") == task.reply_to
            and task.previous.get("status") == "NEEDS_INPUT"
            and task.previous.get("taskChoices")
            and task.previous.get("selectionDay") == task.today.isoformat()
        ):
            fields = ("taskChoices", "selectionDay", "videoId", "readable", "choiceClauses", "selectedGoal")
            menu = {key: task.previous.get(key) for key in fields}
        return query.clarify("不能跳过预览或确认。请先准备草稿，再在预览页单独确认发布。", **menu)
    if _requested(_MAKE_UP, compact):
        return query.clarify("无法编造证据或使用未验证的回执，请说明需要核实的原始数据。")
    if _draft_count(compact) == 0:
        return query.clarify("请确认唯一的草稿条数，范围为一至十条。")
    if not literal_target(task.message):
        if targets.explicit_ids(task.message) - targets.explicit_ids(text):
            return query.clarify("引文中的视频编号不能用作操作目标，请在引文外明确指定视频。")
        if targets.unresolved_id(text):
            return query.clarify("未能确认目标视频，请提供一个有效的视频编号。")
    return None


def fresh_topic(task: Task) -> bool:
    """Never reopen the prior resource for a fresh topic. An explicit reply stays anchored."""
    from .dialogue import _RESET

    text = task.message.strip()
    return not task.reply_to and bool(_RESET.match(text) or text.startswith("先不说这个"))


def depends_on_previous(task: Task, previous: dict) -> bool:
    """A revoked previous turn must not become a silent fallback to public chat."""
    if task.reply_to:
        return True
    if previous.get("feedbackOffer"):
        from .feedback.followup import requested

        if requested(task):
            return True
    text = unquoted(task.message)
    vid = previous.get("videoId")
    if not vid:
        return False
    explicit = targets.explicit_ids(text)
    if explicit and str(vid) not in explicit:
        return False
    return bool(
        _FOLLOW.search(text) or (str(vid) in explicit and re.search("弹幕|评论|创作|反馈|报告", text))
    )


def _switches(text):
    return set(_SWITCH.findall(re.sub(r"\s", "", text)))


async def check_switch(svc, task):
    """An explicit switch continuing a private metric is itself an authorization boundary."""
    if not task.previous.get("metricDate") and not task.previous.get("comparedDates"):
        return
    text = unquoted(task.message)
    if re.search("画面|转写|镜头|剧情|视频内容", text):
        return
    switches = _switches(text)
    if not switches:
        return
    if getattr(getattr(svc, "settings", None), "adaptive_preparation", False):
        from . import adaptive_metric

        # A closed ISO date correction such as 改成2026-01-03 is not a switch to video 2026.
        if not targets.explicit_ids(text) and adaptive_metric.matches(task):
            return
    target = targets.resolve(text, task.context.get("videoId"), supplied=frozenset(switches))
    if target.video_id and target.video_id != task.previous.get("videoId"):
        await targets.VideoAccess(target.video_id).require(svc.bridge, task.principal)


def prepare(task: Task) -> PreparationInput:
    """Never expose a Principal, answer text, raw history, grants or a service handle."""
    text = unquoted(task.message)
    facts = [Fact("message", text, "message"), Fact("today", task.today.isoformat(), "clock")]
    text = read_bindings.normalize_target(windows.proposal_days(text))
    missing = []
    scope = parse(text, orthogonal=True)
    banned = ["publish", *scope.excluded]
    if scope.visual is False:
        banned.append("VIDEO")
    explicit = targets.explicit_ids(text) | _switches(text)
    page = task.context.get("videoId")
    if len(explicit) == 1 and valid_id(vid := next(iter(explicit))):
        facts.append(Fact("video", vid, "message"))
    if valid_id(page):
        facts.append(Fact("page_video", page, "page"))
        position = task.context.get("playbackMs")
        if type(position) is int and 0 <= position <= 3600000:
            facts.append(Fact("page_position", str(position), "page"))
    reference = metric_history.bound(task)
    previous = reference.video if reference else query.previous_video(task)
    if reference:
        # The slot names describe the continuation. Preserve the actual source
        # when a replacement target or day comes from the current message.
        facts.extend(
            (
                Fact("history_video", previous, "message" if task.reply_to else "history"),
                Fact("history_kind", "metric", "history"),
                Fact("history_date", reference.day, "message" if query._DATE.search(text) else "history"),
            )
        )
    elif previous:
        facts.append(Fact("history_video", previous, "history"))
        receipts = task.previous["evidence"]
        for key, kind in (
            ("data", "metric"),
            ("analysis", "overview"),
            ("feedback", "feedback"),
            ("videoContent", "video"),
            ("transcript", "transcript"),
            ("lookup", "history"),
        ):
            if all(e.get(key) for e in receipts):
                facts.append(Fact("history_kind", kind, "history"))
                break
        if len(receipts) == 1 and (data := receipts[0].get("data")):
            values = query._previous_metrics(task, demo=data.get("demo") is True)
            if values:
                facts.append(Fact("history_date", values[0]["date"], "history"))
    elif read_bindings.next_catalog(task):
        facts.append(Fact("history_kind", "catalog", "history"))
    if explicit or page:
        if targets.resolve(text, page, supplied=frozenset(explicit)).conflict:
            missing.append("unambiguous_video")
    elif not previous:
        missing.append("video")
    if scope.explicit and scope.sources:
        facts.append(Fact("sources", ",".join(scope.sources), "message"))
    if scope.conflict:
        missing.append("sources")
    if dates := query._DATE.findall(windows.normalize(text, task.today)):
        facts.append(Fact("date_mentions", ",".join(dates), "message"))
    if count := _draft_count(text):
        facts.append(Fact("count", str(count), "message"))
    if "草稿" in text and (kind := draft_plan.parse(text).kind):
        facts.append(Fact("kind", kind, "message"))
    ranked = tuple(sorted(_HINTS, key=lambda k: not re.search(_HINTS[k], text)))
    return PreparationInput(
        task.message,
        task.today,
        tuple(facts),
        tuple(dict.fromkeys(banned)),
        tuple(missing),
        CandidateSet(ranked),
    )
