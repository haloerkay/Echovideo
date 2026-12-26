"""Bind a save to the user's own words. Caller owns the transaction."""

import re
from collections import Counter
from datetime import datetime
from uuid import uuid4

from . import memory_consolidation, memory_vectors
from . import memory_learning as learning
from .ledger import fingerprint, stamp
from .memory_policy import check_capacity

ORIGINS = "memory_origins"
_PENDING = re.compile(
    r"(?:请|麻烦|帮我)?(?:记住|记一下|记下|保存到记忆|存入记忆)(?:我的)?(偏好|个人事实|目标)"
)
_INVITE = re.compile(
    r"(?:需要|要|可以|能否|是否需要|要不要)(?:我|帮你|我帮你)?(?:记住|保存)(?:这个|这条|这点|这件事|这条偏好|这个偏好|你的偏好)?(?:吗|么)?[？?]"
)
_ANY_INVITE = re.compile(r"(?:记住|存进|保存|记忆).{0,60}[？?]")
_BATCH = re.compile(
    r"(?:请|帮我|麻烦)?(?:记住|保存|记下)(?:刚才|上面|前面|前|上)(?:我说的)?这?([二两三四234])(?:条|点|句)(?:信息|偏好|记忆)?"
)


async def invalidate(tx, owner, mid=None):
    """Derived data is erased even when its creation has since been disabled."""
    await memory_vectors.invalidate(tx, owner, mid)
    await memory_consolidation.invalidate(tx, owner, mid)


def pending_kind(q):
    if match := _PENDING.fullmatch(q):
        return learning.LABELS[match[1]]


def confirmation(q, previous):
    return bool(
        learning.SHORT.fullmatch(q)
        or _BATCH.fullmatch(q)
        or (previous.get("memoryPending") and learning.YES.fullmatch(q))
        or (
            learning.YES.fullmatch(q)
            and _ANY_INVITE.search(
                previous.get("clarification") or (previous.get("answer") or {}).get("text", "")
            )
        )
    )


async def _previous(tx, owner, row, *, earlier=False):
    rid = row["previous"]
    if not rid or row["request"].get("context"):
        return None
    previous = await tx.get(owner, "runs", rid)
    if not previous:
        return None
    snap, old = row["snapshot"], previous["snapshot"]
    session = await tx.get(owner, "sessions", snap["sessionId"])
    n = snap["turnSeq"]
    if (
        not session
        or n < 2
        or session["runs"][n - 2 : n] != [rid, snap["runId"]]
        or (old["runId"], old["sessionId"], old["turnSeq"]) != (rid, snap["sessionId"], n - 1)
        or previous.get("memoryEpochs") != row["memoryEpochs"]
        or previous.get("memorySequence") != row["memorySequence"]
        or previous["request"].get("context")
        or previous["evidence"]
        or old.get("task")
        or any(
            previous["meta"].get(key)
            for key in ("memoryRefs", "videoId", "historyAccess", "videoEvidence", "chatParent")
        )
    ):
        return None
    if old["status"] == "NEEDS_INPUT":
        linked = row["request"].get("replyToRunId") == rid
        if not linked and not (earlier and previous["meta"].get("memoryPending") == "confirm"):
            return None
        if previous["tools"] not in ([], ["ask_clarification"]):
            return None
        if not (previous["meta"].get("memoryPending") or previous["meta"].get("chatPending")):
            return None
    elif old["status"] != "SUCCEEDED" or previous["tools"] or not previous["meta"].get("plainChat"):
        return None
    return previous


async def source(tx, owner, row):
    """A source fingerprint, never its text, goes into delivery metadata."""
    msg = row["request"]["message"].strip()
    inline = learning.inline_batch(msg)
    if inline is not None:
        if not inline or row["request"].get("replyToRunId"):
            return None, None
        return inline, fingerprint([row["snapshot"]["runId"], msg, inline])
    if batch := _BATCH.fullmatch(msg.rstrip("。！! ")):
        count = int(batch[1].translate(str.maketrans("二两三四", "2234")))
        cursor = row
        facts, sources = [], []
        for index in range(count):
            cursor = await _previous(tx, owner, cursor, earlier=index > 0)
            if not cursor:
                return None, None
            original = cursor["request"]["message"].strip()
            fact = learning.standalone(original)
            if not fact or (msg.rstrip("。！! ").endswith("偏好") and fact[0] != "PREFERENCE"):
                return None, None
            facts.append(fact)
            sources.append([cursor["snapshot"]["runId"], original])
        return facts[::-1], fingerprint([row["snapshot"]["runId"], msg, sources, facts])
    fact, proof = await _single(tx, owner, row, msg)
    return ([fact] if fact else None), proof


async def _single(tx, owner, row, msg):
    split = learning.split_metric(msg)
    if split and row["request"].get("replyToRunId"):
        return None, None
    main = split[0] if split else msg
    rid = row["snapshot"]["runId"]
    if fact := learning.candidate(main, True):
        return fact, fingerprint([rid, msg, fact])
    # Labeled sensitive input has a failed job receipt even when it also
    # contains a negation. It must be rejected again on every retry.
    if not split and (save := learning.SAVE.fullmatch(msg)):
        from .native_dialog import sensitive

        label = re.fullmatch(r"(?:我的)?(偏好|个人事实|目标)[：: ]+(.+)", save[1])
        if label and sensitive(label[2]):
            fact = learning.LABELS[label[1]], label[2]
            return fact, fingerprint([rid, msg, fact])
    prev = await _previous(tx, owner, row)
    if not prev:
        return None, None
    original = prev["request"]["message"].strip()
    q = msg.rstrip("。！! ")
    pending = prev["meta"].get("memoryPending")
    if pending in learning.LABELS.values():
        if (
            pending != pending_kind(original.rstrip("。？！!? "))
            or learning.YES.fullmatch(q)
            or learning.SHORT.fullmatch(q)
        ):
            return None, None
        if learning.SAVE.fullmatch(msg) or re.search("视频|弹幕|发布|记忆|删除|忘记|改写|清空", msg):
            return None, None
        fact = learning.declaration(msg, pending)
    else:
        snap = prev["snapshot"]
        invite = snap.get("clarification") or (snap.get("answer") or {}).get("text", "")
        if not (
            learning.SHORT.fullmatch(q)
            or (learning.YES.fullmatch(q) and (pending == "confirm" or _INVITE.fullmatch(invite.strip())))
        ):
            return None, None
        fact = learning.standalone(original)
    if fact:
        return fact, fingerprint([rid, msg, row["previous"], original, fact])
    return None, None


async def _plan(tx, owner, row, content, explicit, entries):
    snap = row["snapshot"]
    now = snap["createdAt"]
    identity = learning.identity(content["kind"], content["text"])
    matches = []
    for item in entries:
        existing = item["content"]
        if existing["scope"] != learning.SELF or existing["kind"] != content["kind"] or existing["expiresAt"]:
            continue
        other = learning.identity(existing["kind"], existing["text"])
        same = content == existing or bool(identity and identity == other)
        if same or (identity and other and identity[0] == other[0]):
            matches.append((item, same))
    if len(matches) > 1:
        return "CONFLICT", None
    mid, version, decision = str(uuid4()), 1, "ADD"
    if matches:
        current, same = matches[0]
        mid = current["id"]
        origin = await tx.get(owner, ORIGINS, mid)
        if not origin or origin["version"] != current["version"]:
            return ("NOOP_DUPLICATE" if same else "CONFLICT"), None
        if datetime.fromisoformat(origin["observed"]) >= datetime.fromisoformat(now):
            return "STALE", None
        if origin["explicit"] and not explicit:
            return ("NOOP_DUPLICATE" if same else "CONFLICT"), None
        version = current["version"] + int(not same)
        decision = "NOOP_DUPLICATE" if same else "SUPERSEDE_AUTO"
    return decision, (mid, version)


async def commit(tx, owner, row, conf, contents, explicit):
    """Plan the entire set before writing. A conflict cannot cause a partial save."""
    entries = (await tx.scan(owner, "memory")).values()
    latest = {}
    counts = Counter()
    for content in contents:
        kind, text = content["kind"], content["text"]
        attr = learning.identity(kind, text)
        key = (kind, attr[0] if attr else None, None if attr else text)
        if key in latest:
            counts["NOOP_DUPLICATE" if text == latest[key]["text"] else "STALE"] += 1
        latest[key] = content
    changes = []
    for content in latest.values():
        decision, target = await _plan(tx, owner, row, content, explicit, entries)
        if decision in {"STALE", "CONFLICT"}:
            return {decision: 1}
        counts[decision] += 1
        if target:
            changes.append((content, decision, *target))
    check_capacity(entries, counts["ADD"])
    for change in changes:
        await _apply(tx, owner, row["snapshot"], conf, explicit, *change)
    return dict(counts)


async def _apply(tx, owner, snap, conf, explicit, content, decision, mid, version):
    if decision == "SUPERSEDE_AUTO":
        await invalidate(tx, owner, mid)
    elif decision == "NOOP_DUPLICATE":
        # An unchanged value can acquire a newer source, changing its stale/explicit status.
        await memory_consolidation.invalidate(tx, owner, mid)
    if decision != "NOOP_DUPLICATE":
        conf["sequence"] += 1
        await tx.put(
            owner,
            "memory",
            mid,
            dict(id=mid, sequence=conf["sequence"], version=version, content=content, createdAt=stamp()),
        )
        await tx.put(owner, "prefs", "memory", conf)
    # A reaffirmation advances the ordering boundary without changing public
    # versions. Only the latest supporting session backs the learned entry.
    await tx.put(
        owner,
        ORIGINS,
        mid,
        dict(
            session=snap["sessionId"],
            run=snap["runId"],
            version=version,
            observed=snap["createdAt"],
            explicit=explicit,
        ),
    )


async def remove_session(tx, owner, sid, runs):
    """Deleting the source removes derived entries but never owner-authored edits."""
    removed = 0
    for mid, source in (await tx.scan(owner, ORIGINS)).items():
        if source["session"] != sid:
            continue
        entry = await tx.get(owner, "memory", mid)
        if entry and source["version"] == entry["version"]:
            await invalidate(tx, owner, mid)
            await tx.delete(owner, "memory", mid)
            removed += 1
        await tx.delete(owner, ORIGINS, mid)
    if removed:
        from .chat_digest import clear

        await clear(tx, owner)
        # Even if the feature is currently disabled, preserve stored settings.
        conf = await tx.get(owner, "prefs", "memory")
        conf.update(sequence=conf["sequence"] + removed, eraseEpoch=conf["eraseEpoch"] + 1)
        await tx.put(owner, "prefs", "memory", conf)
    for key, record in (await tx.scan(owner, "memory_retry")).items():
        if record["result"]["runId"] in runs:
            await tx.delete(owner, "memory_retry", key)
