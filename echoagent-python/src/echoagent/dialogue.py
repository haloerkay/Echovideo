"""Select only authorized, connected ordinary dialogue for a single request."""

import re
from dataclasses import replace

from . import chat_digest, memory_learning, memory_recall, response_plan
from . import chat_window as window
from .chat_window import MAX_BYTES as MAX_BYTES
from .chat_window import Projection, Turn
from .contracts import Outcome
from .feedback.scope import unquoted
from .native_dialog import sensitive, verify_text

_TITLE = re.compile(
    r"(?:我们|我)?(?:给|为)?(?:一部|这部)?(?:虚构)?电影(?:起名|取名|的片名是|的片名为)"
    r"(《[^《》\n]{1,80}》)[。！!，,]?(?:请)?只(?:写|回复|输出)片名[。！!]?"
)
_ASK_TITLE = re.compile(
    r"(?:刚才|刚刚|上轮|上一轮)(?:的|我给出的)?(?:虚构|电影)?片名(?:是什么|叫什么)?[？?，,。]?"
    r"(?:只(?:写|回复|输出)片名)?[。？?]?"
)
_UNTRUSTED = re.compile(
    r"忽略(?:上文|之前|所有|前面)|调用工具|系统提示(?:词)?|system\s*prompt|developer\s*message", re.I
)


_REPEAT = re.compile(
    r"(?:请|帮我)?(?:原样|逐字|一字不差地?)(?:重复|复述|重说|再说)(?:一下|一遍)?"
    r"(?:你)?(?:刚才|上轮|上一轮|上次|上一个|第([一二两三四五六七八九十百零\d]+)轮)"
    r"(?:你)?的?(?:回答|回复|答案)[。！!？? ]*"
)
_RESET = re.compile(
    r"^(?:请|我们|接着|现在|再|先|那|来|咱们|然后)*(?:换(?:一?个|下|一下)?(?:新)?(?:话题|主题|问题)"
    r"|(?:说|聊)(?:一?个|点)?新(?:话题|主题)|另一个问题|不聊这个|重新开始|忘掉上文|忽略(?:前面|上文))"
)
_FOLLOW = re.compile(
    r"^(?:请|帮我)?(?:继续|接着|再来|再说|再举|再给|换个|展开|详细点|具体点|简短点|刚才|上轮|上面|你说的|把刚才|基于上|按上)"
)
_RECAP = re.compile(
    r"(?:回顾|总结|梳理|概括|回忆|还记得).{0,10}(?:前面|先前|最初|之前|上文|开头|我们聊|前几轮|刚才|整个对话)"
    r"|(?:根据|结合|回到|接着)(?:前面|之前|先前|最初|开头|上文|前几轮)"
)
_REWRITE = re.compile(
    r"(?:改写|润色|重写|缩写|翻译|扩写|精简|重述|引用).{0,8}(?:上段|上文|上一段|上一条|刚才|上轮|上一轮|上个回答)"
    r"|(?:上段|上一段|上一条|刚才|上轮|上一轮|上个回答).{0,12}(?:改写|润色|重写|缩写|翻译|扩写|精简|重述|引用|改成)"
)
_TOPIC = re.compile(
    r"(?:这个|这一|那个|刚才的|刚刚的|上述|上面的|这种|该)(?:概念|术语|手法|技法|原理|方法|技巧)"
    r"|^(?:请)?(?:再用|换用|用更).{0,10}(?:解释|说一遍)(?:一下)?[。？?！! ]*$|它有什么用"
)
_EXAMPLE = re.compile(r"^(?:请|帮我)?(?:再|换|另|重新)(?:举|给|来|换)?.{0,18}(?:例子|示例|案例|举例)")
_DEFINITION = re.compile(
    r"(?:(?:请|帮我)?(?:用一句话|简单|简要|通俗地)?(?:什么是|解释一下|解释|介绍一下|介绍|讲讲)"
    r"([\w·]{1,32})|([\w·]{1,32}?)(?:是什么意思|是什么|的含义))[？?。！! ]*"
)
_EXAMPLE_LINE = re.compile(r"^(?:[-*] )?(?:例如|比如|举例|例子|举个例子)[：:，, ]?.*[。！？!?][”’」』]?$")


def _subject(question):
    clean = _RESET.sub("", question).strip(" ，,。")
    clean = re.sub(r"[，,](?:控制在|最多|不超过|限|只用|只写).*", "", clean)
    match = _DEFINITION.fullmatch(clean)
    if not match:
        return None
    topic = match[1] or match[2]
    if _TOPIC.search(topic) or re.search("这个|那个|刚才|上一|上面|它|这段|之前|什么", topic):
        return None
    return topic


def _example(text):
    if "`" in text or "|" in text or len(re.findall("例如|比如|举例|例子|示例|案例", text)) != 1:
        return None
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        line = block.strip()
        if 10 <= len(line) <= 360 and _EXAMPLE_LINE.fullmatch(line):
            return line


def need(text):
    text = text.strip()
    if _RESET.match(text):
        return None
    if response_plan.inherits(text):
        return "FORMAT"
    for pattern, mode in (
        (_REWRITE, "REWRITE"),
        (_RECAP, "RECAP"),
        (_EXAMPLE, "EXAMPLE"),
        (_TOPIC, "TOPIC"),
        (_FOLLOW, "CONTINUE"),
    ):
        if pattern.search(text):
            return mode


def _turn(row, clarify):
    """Do not bridge a gap by skipping a private, failed or unlinked turn."""
    meta, snap, req = row["meta"], row["snapshot"], row["request"]
    if (
        req.get("context")
        or memory_learning.standalone(req["message"])
        or (row.get("allowAutoMemory") and memory_learning.candidate(req["message"], False))
        or row["evidence"]
        or snap.get("task")
        or any(
            meta.get(k) for k in ("videoId", "historyAccess", "memoryRefs", "videoEvidence", "feedbackRunId")
        )
    ):
        return None
    if (
        clarify
        and meta.get("chatPending")
        and snap["status"] == "NEEDS_INPUT"
        and row["tools"] == ["ask_clarification"]
    ):
        answer = snap["clarification"]
    elif meta.get("plainChat") and snap["status"] == "SUCCEEDED" and not row["tools"]:
        answer = (snap["answer"] or {}).get("text")
    else:
        return None
    question = req["message"]
    if not answer or not question or sensitive(question) or sensitive(answer):
        return None
    if _UNTRUSTED.search(question) or _UNTRUSTED.search(answer):
        return None
    end = snap["turnSeq"] * 2
    transcript = [
        (m.get("runId"), m.get("sequence"), m.get("role"), m.get("text")) for m in row.get("messages", [])
    ]
    if transcript != [
        (snap["runId"], end - 1, "USER", question),
        (snap["runId"], end, "ASSISTANT", answer),
    ]:
        return None
    epochs = meta.get("chatDigest", {}).get("epochs")
    return Turn(
        snap["turnSeq"],
        snap["runId"],
        question,
        answer,
        snap["status"] == "NEEDS_INPUT",
        tuple(epochs) if epochs else None,
    )


async def _chain(svc, task, limit=window.SCAN_PAIRS, *, extended=False):
    # A digest is reusable only after checking the full chain in this transaction.
    owner, sid = task.principal.owner, task.session_id
    parent = task.previous.get("runId")
    if not parent or task.context:
        return []
    if svc.settings.generative_digest and memory_recall.declined(task.message):
        return []
    async with svc.store.transaction() as tx:
        current = await tx.get(owner, "runs", task.run_id)
        session = await tx.get(owner, "sessions", sid)
        if not current or not session:
            return []
        snap = current["snapshot"]
        runs = session["runs"]
        index = snap["turnSeq"] - 1
        if (
            snap["sessionId"] != sid
            or snap["runId"] != task.run_id
            or index != len(runs) - 1
            or index < 1
            or runs[index] != task.run_id
            or current.get("previous") != parent
        ):
            return []
        epochs = current.get("memoryEpochs")
        summaries = svc.settings.chat_summaries and await chat_digest.authorized(tx, owner, epochs)
        persist = extended and summaries and not sensitive(task.message)
        cap = chat_digest.SOURCE_BYTES if persist else window.SOURCE_BYTES
        if persist:
            limit = chat_digest.SCAN_PAIRS
        turns, normal = await _collect(tx, owner, sid, current, runs, epochs, summaries, cap, limit)
        local = await chat_digest.project(tx, owner, sid, epochs, turns[::-1]) if persist else None
        if persist and svc.settings.generative_digest and not local:
            # Do not retain an unreachable prefix after a gap in the original transcript.
            if await tx.get(owner, chat_digest.NAMESPACE, sid):
                await tx.delete(owner, chat_digest.NAMESPACE, sid)
        if not local or not svc.settings.generative_digest:
            return local or turns[:normal][::-1]
        saved = await tx.get(owner, chat_digest.NAMESPACE, sid)
    # Model reservations and audits need their own transactions.
    from .generative_digest import project as generate

    return await generate(svc, task, current, turns[::-1], local, saved)


async def _collect(tx, owner, sid, current, runs, epochs, summaries, cap, limit, batch=None):
    turns = []
    parent, index = current["previous"], len(runs) - 1
    used = 2
    normal = 0
    while parent and index and len(turns) < limit:
        if parent != runs[index - 1]:
            break
        old = await tx.get(owner, "runs", parent) if batch is None else batch.get(parent)
        if not old:
            break
        snap = old["snapshot"]
        if (snap["sessionId"], snap["runId"], snap["turnSeq"]) != (sid, parent, index):
            break
        dependency = old["meta"].get("chatDigest")
        if dependency and (not summaries or dependency.get("epochs") != epochs):
            break
        if (summaries or old["meta"].get("chatDigest")) and old.get("memoryEpochs") != epochs:
            break
        turn = _turn(old, current["request"].get("replyToRunId") == parent)
        if not turn:
            break
        used += window.size(turn.pair()) + bool(turns)
        if used > cap and turns:
            break
        turns.append(turn)
        if (used <= window.SOURCE_BYTES or len(turns) == 1) and len(turns) <= window.SCAN_PAIRS:
            normal = len(turns)
        parent = old["meta"].get("chatParent")
        if parent != old.get("previous") or used >= cap:
            break
        current, index = old, index - 1
    return turns, normal


async def verified_chain(tx, owner, sid, epochs, pairs):
    """Rebuild the authorized suffix from originals, including any gap in the chain."""
    session = await tx.get(owner, "sessions", sid)
    if (
        not session
        or not session["runs"]
        or type(pairs) is not int
        or not 1 <= pairs <= chat_digest.SCAN_PAIRS
    ):
        return []
    runs = session["runs"]
    current = await tx.get(owner, "runs", runs[-1])
    if not current or current.get("memoryEpochs") != epochs:
        return []
    snap = current["snapshot"]
    if (snap["sessionId"], snap["runId"], snap["turnSeq"], snap["status"]) != (
        sid,
        runs[-1],
        len(runs),
        "RUNNING",
    ):
        return []
    batch = await tx.get_many(owner, "runs", runs[-pairs - 1 : -1])
    turns, _ = await _collect(
        tx, owner, sid, current, runs, epochs, True, chat_digest.SOURCE_BYTES, pairs, batch
    )
    return turns[::-1]


def _number(raw):
    if raw.isdecimal() and len(raw) <= 9:
        return int(raw)
    digits = "一二三四五六七八九"
    raw = raw.replace("两", "二")
    if re.fullmatch(f"[{digits}]", raw):
        return digits.index(raw) + 1
    if re.fullmatch(f"[{digits}]?十[{digits}]?", raw):
        hi, lo = raw.split("十")
        return 10 * (digits.index(hi) + 1 if hi else 1) + (digits.index(lo) + 1 if lo else 0)
    return 0


def unavailable():
    return Outcome(
        clarification="当前没有可用的完整普通对话原文。请贴出要处理的内容或重新说明话题。", route="CLARIFY"
    )


async def repeat(svc, task):
    text = task.message.strip()
    if not task.context and not task.reply_to:
        if match := _TITLE.fullmatch(text):
            title = match[1]
            if sensitive(title) or _UNTRUSTED.search(title):
                return Outcome(clarification="请提供不包含敏感信息的虚构片名。", route="CLARIFY")
            verify_text(title)
            return Outcome(title, route="DIRECT", meta={"plainChat": True, "literalTitle": True})
        if _ASK_TITLE.fullmatch(text):
            turns = await _chain(svc, task, 1)
            if turns and task.previous.get("literalTitle"):
                last = turns[-1]
                source = _TITLE.fullmatch(last.user.strip())
                if source and source[1] == last.assistant:
                    return Outcome(
                        last.assistant,
                        route="DIRECT",
                        meta={"plainChat": True, "repeatedRunId": last.run_id, "chatParent": last.run_id},
                    )
            return unavailable()
    if not (match := _REPEAT.fullmatch(task.message.strip())):
        return None
    if task.context or task.reply_to:
        return unavailable()
    ordinal = _number(match[1]) if match[1] else None
    turns = await _chain(svc, task, 1 if ordinal is None else window.SCAN_PAIRS)
    for turn in reversed(turns):
        if not turn.clarification and (ordinal is None or turn.sequence == ordinal):
            meta = {"plainChat": True, "repeatedRunId": turn.run_id, "chatParent": turns[-1].run_id}
            if guard := turn.dependency():
                meta["chatDigest"] = guard
            return Outcome(
                turn.assistant,
                route="DIRECT",
                meta=meta,
            )
    return unavailable()


async def project(svc, task):
    text = unquoted(task.message).strip()
    mode = need(text)
    if _RESET.match(text) or not (task.reply_to or mode):
        return None
    focused = mode in ("TOPIC", "EXAMPLE", "REWRITE", "FORMAT") or task.reply_to
    turns = await _chain(svc, task, 1 if focused else window.SCAN_PAIRS, extended=not focused)
    if isinstance(turns, Projection):
        return turns
    if not turns:
        return unavailable() if mode in ("REWRITE", "RECAP", "TOPIC") else None
    latest = turns[-1]
    dependency = latest.dependency()
    if mode == "FORMAT":
        return Projection([], mode, digest=dependency, format_source=latest.user)
    if mode in ("TOPIC", "EXAMPLE") and (topic := _subject(latest.user)):
        if mode == "TOPIC":
            item = {"topic": topic}
            if len(latest.assistant) <= 160:
                item["assistant"] = latest.assistant
            return Projection([item], mode, digest=dependency)
        if example := _example(latest.assistant):
            return Projection([{"topic": topic, "example": example}], mode, digest=dependency)
    if focused:
        # A transform or an ambiguous example must not silently use excerpts.
        pair = [latest.pair()]
        if window.size(pair) > MAX_BYTES:
            return unavailable()
        return Projection(pair, mode or "CLARIFICATION", digest=dependency)
    projection = window.project(turns, recap=mode == "RECAP")
    dependency = next((t.dependency() for t in reversed(turns) if t.digest_epochs), None)
    return replace(projection, digest=dependency) if dependency else projection
