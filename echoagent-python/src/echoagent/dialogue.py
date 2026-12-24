"""Project only consecutive, explicitly linked public chat pairs into model input."""

import json
import re

from .contracts import Outcome
from .native_dialog import _FOLLOW, _SECRET

MAX_PAIRS = 4
MAX_BYTES = 6000

_REPEAT = re.compile(
    r"^(?:请|帮我)?(?:原样|逐字|一字不差地?)(?:重复|复述|重说|再说)(?:一下|一遍)?"
    r"(?:你)?(?:刚才|上轮|上一轮|上次|上一个)(?:你)?的?(?:回答|回复|答案)[。！!？? ]*$"
)


def _pair(previous, clarify=False):
    # User prompts are untrusted material too. Do not reintroduce website
    # context, memory, tool output, credentials or failed attempts in history.
    if any(
        previous.get(k)
        for k in ("videoId", "context", "historyAccess", "evidence", "memoryRefs", "videoEvidence")
    ):
        return None
    if clarify and previous.get("chatPending") and previous.get("status") == "NEEDS_INPUT":
        text = previous.get("clarification")
    elif previous.get("plainChat") and previous.get("status") == "SUCCEEDED":
        text = (previous.get("answer") or {}).get("text")
    else:
        return None
    question = previous.get("message")
    if (
        not text
        or not question
        or _SECRET.search(re.sub(r"[\s\u200b-\u200f\ufeff]", "", question + " " + text))
    ):
        return None
    return dict(user=question, assistant=text)


def repeat(task):
    if task.context or task.reply_to or not _REPEAT.fullmatch(task.message.strip()):
        return None
    if pair := _pair(task.previous):
        return Outcome(
            pair["assistant"],
            route="DIRECT",
            meta={"plainChat": True, "repeatedRunId": task.previous["runId"]},
        )
    return Outcome(
        clarification="当前没有可以逐字复述的上一轮普通回答。请说明要继续的话题。", route="CLARIFY"
    )


def packed(pairs):
    return json.dumps(pairs, ensure_ascii=False, separators=(",", ":"))


async def project(svc, task):
    if task.context or not (task.reply_to or _FOLLOW.search(task.message.strip())):
        return []
    owner, sid = task.principal.owner, task.session_id
    async with svc.store.transaction() as tx:
        row = await tx.get(owner, "runs", task.run_id)
        if not row or row["snapshot"]["sessionId"] != sid:
            return []
        version = row["snapshot"].get("executionPolicy", {}).get("context", {}).get("projectionVersion")
        limit = MAX_PAIRS if version == "echovideo-v4" else 1
        parent = task.previous.get("runId")
        if not parent or parent != row.get("previous"):
            return []
        pairs = []
        for i in range(limit):
            old = await tx.get(owner, "runs", parent)
            if not old:
                break
            snap = old["snapshot"]
            if (
                snap["sessionId"] != sid
                or snap["runId"] != parent
                or snap["turnSeq"] + 1 != row["snapshot"]["turnSeq"]
                or (old.get("tools") and old["tools"] != ["ask_clarification"])
            ):
                break
            previous = {
                **old["meta"],
                "status": snap["status"],
                "answer": snap["answer"],
                "clarification": snap["clarification"],
                "message": old["request"]["message"],
                "context": old["request"].get("context"),
                "evidence": old["evidence"],
            }
            clarify = bool(
                i == 0 and task.reply_to == parent or i > 0 and row["request"].get("replyToRunId") == parent
            )
            pair = _pair(previous, clarify)
            if not pair:
                break
            if len(packed([pair, *pairs]).encode()) > MAX_BYTES:
                # Keep a complete JSON record and mark any abridgement. Exact
                # recall never takes this branch. It reads the saved answer.
                if not pairs:
                    pair = dict(user=pair["user"][:300], assistant=pair["assistant"][:500], abridged=True)
                    if len(packed([pair]).encode()) <= MAX_BYTES:
                        pairs.append(pair)
                break
            pairs.insert(0, pair)
            parent = old["meta"].get("chatParent")
            if not parent or parent != old.get("previous"):
                break
            row = old
    return pairs
