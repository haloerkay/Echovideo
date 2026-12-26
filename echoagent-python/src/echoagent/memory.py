"""Observable memory API. Reads are version-checked, scoped and opt-in."""

import html
import os
import re
from dataclasses import replace
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from . import chat_digest, memory_recall, memory_sources, memory_support, memory_vectors, query
from . import memory_learning as learning
from .business import valid_id
from .contracts import AgentError, Outcome
from .ledger import fingerprint, stamp
from .memory_policy import QuotaExceeded, check_capacity, keywords, listed_topics, topic_key, visible
from .native_dialog import sensitive


def enabled():
    # Existing Python installations expose this API unless disabled explicitly.
    return os.getenv("ECHO_MEMORY_ENABLED", "1") == "1"


async def deployed():
    if not enabled():
        raise AgentError("NOT_FOUND", 404)


router = APIRouter(dependencies=[Depends(deployed)])
DEFAULT = {
    "sequence": 0,
    "consentEpoch": 0,
    "eraseEpoch": 0,
    "version": 0,
    "mode": "ON",
    "autoExtract": False,
}
Key = Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_.:-]{1,128}$")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Scope(Input):
    type: Literal["USER", "TOPIC", "VIDEO"]
    key: str = Field(max_length=64)

    @model_validator(mode="after")
    def validate_key(self):
        match self.type:
            case "USER":
                if self.key != "self":
                    raise ValueError
            case "TOPIC":
                self.key = str(UUID(self.key))
            case "VIDEO":
                if not valid_id(self.key):
                    raise ValueError
        return self


class Content(Input):
    scope: Scope
    kind: Literal["PREFERENCE", "GOAL", "PROFILE", "EPISODE", "EXPERIENCE", "SESSION_SUMMARY"]
    text: str = Field(min_length=1, max_length=1024)
    expiresAt: AwareDatetime | None = None

    @model_validator(mode="after")
    def check(self):
        self.text = self.text.strip()
        if (
            not self.text
            or len(self.text.encode()) > 1024
            or re.search(
                r"-----BEGIN .*PRIVATE KEY-----|Bearer\s+\S{12,}|sk-[\w-]{20,}|(?:api[_-]?key|password|secret[_-]?key|密码|密钥|cookie|access[_-]?token)\s*[:=：]\s*\S+|[\x00-\x08\x0b-\x1f\x7f-\x9f]",
                self.text,
                re.I,
            )
        ):
            raise ValueError
        return self


class Change(Input):
    # The Python API has always treated 0 on PATCH as a stale version (409).
    expectedVersion: int = Field(ge=0, lt=2**63, strict=True)
    content: Content


class Automatic(Input):
    expectedVersion: int = Field(ge=0, strict=True)
    enabled: bool = Field(strict=True)


class Mode(Input):
    expectedVersion: int = Field(ge=0, strict=True)
    mode: Literal["ON", "READ_ONLY", "OFF"]


class Topic(Input):
    name: str = Field(min_length=1, max_length=40)


async def actor(request):
    svc = request.app.state.service
    return svc, await svc.authenticate(request)


async def authorize(svc, p, scope):
    if scope["type"] == "VIDEO":
        await svc.bridge.require(p, scope["key"], readable=True)
    elif scope["type"] == "TOPIC" and not await svc.store.get(p.owner, "topics", scope["key"]):
        raise AgentError("MEMORY_NOT_FOUND", 404)


async def settings(store, owner):
    if not enabled():
        return {**DEFAULT, "mode": "OFF"}
    return await store.get(owner, "prefs", "memory") or {
        **DEFAULT,
        "autoExtract": os.getenv("ECHO_MEMORY_AUTO_EXTRACT") == "1",
    }


@router.get("/memory-settings")
async def prefs(request: Request):
    svc, p = await actor(request)
    return await settings(svc.store, p.owner)


@router.put("/memory-settings/automatic")
async def automatic(request: Request, body: Automatic):
    return await configure(request, body.expectedVersion, autoExtract=body.enabled)


@router.patch("/memory-settings")
async def mode(request: Request, body: Mode):
    return await configure(request, body.expectedVersion, mode=body.mode)


async def configure(request, version, **changes):
    svc, p = await actor(request)
    async with svc.store.transaction() as tx:
        conf = await settings(tx, p.owner)
        if conf["version"] != version:
            raise AgentError("MEMORY_VERSION_CONFLICT", 409)
        if changes.get("mode") == conf["mode"]:
            return conf
        conf.update(changes, version=version + 1, consentEpoch=conf["consentEpoch"] + 1)
        await chat_digest.clear(tx, p.owner)
        await memory_sources.invalidate(tx, p.owner)
        await tx.put(p.owner, "prefs", "memory", conf)
        return conf


@router.get("/memory-topics")
async def topics(request: Request):
    svc, p = await actor(request)
    return listed_topics((await svc.store.scan(p.owner, "topics")).values())


@router.post("/memory-topics")
async def topic(request: Request, body: Topic):
    svc, p = await actor(request)
    name = body.name.strip()
    if not name or re.search(r"[\x00-\x1f\x7f-\x9f]", name):
        raise AgentError("INVALID_REQUEST")
    normalized = topic_key(name)
    # Reuse the first spelling and ID across concurrent retries.
    async with svc.store.transaction() as tx:
        existing = (await tx.scan(p.owner, "topics")).values()
        matches = [item for item in existing if topic_key(item["name"]) == normalized]
        if matches:
            # Legacy stores can contain both a full-width and an ASCII spelling.
            exact = [item for item in matches if item["name"].lower() == name.lower()]
            candidates = exact or matches
            if len(candidates) != 1:
                raise AgentError("MEMORY_VERSION_CONFLICT", 409)
            return {"id": candidates[0]["id"]}
        tid = str(uuid4())
        await tx.put(p.owner, "topics", tid, {"id": tid, "name": name})
        return {"id": tid}


@router.get("/memories")
async def page(
    request: Request,
    scopeType: str = "USER",
    scopeKey: str = "self",
    beforeSequence: int = 2**63 - 1,
    limit: int = 20,
    query: str = "",
):
    svc, p = await actor(request)
    if not 1 <= limit <= 50 or not 0 < beforeSequence < 2**63 or len(query.encode()) > 256:
        raise AgentError("INVALID_REQUEST")
    try:
        scope = Scope(type=scopeType, key=scopeKey).model_dump()
    except ValueError:
        raise AgentError("INVALID_REQUEST") from None
    if scope["type"] == "VIDEO":
        await authorize(svc, p, scope)
    terms = keywords(query, 16) if query.strip() else None
    if terms is not None and not terms:
        return dict(items=[], moreAvailable=False, nextBeforeSequence=0)
    async with svc.store.transaction() as tx:
        entries = [
            entry
            for entry in (await tx.scan(p.owner, "memory")).values()
            if entry["content"]["scope"] == scope
            and entry["sequence"] < beforeSequence
            and visible(entry)
            and (terms is None or not terms.isdisjoint(keywords(entry["content"]["text"], 1024)))
        ]
        entries = await memory_support.supported(tx, p.owner, entries)
    entries.sort(key=lambda e: e["sequence"], reverse=True)
    items = [memory_support.public(entry) for entry in entries[:limit]]
    return dict(
        items=items,
        moreAvailable=len(entries) > limit,
        nextBeforeSequence=items[-1]["sequence"] if len(entries) > limit else 0,
    )


@router.get("/memories/{id}")
async def read(request: Request, id: UUID):
    svc, p = await actor(request)
    item = await svc.store.get(p.owner, "memory", str(id))
    if not item or not visible(item):
        raise AgentError("MEMORY_NOT_FOUND", 404)
    await authorize(svc, p, item["content"]["scope"])
    # The website authorization above can yield to a concurrent edit.
    async with svc.store.transaction() as tx:
        current = await tx.get(p.owner, "memory", str(id))
        if not current or not visible(current) or not await memory_support.supported(tx, p.owner, [current]):
            raise AgentError("MEMORY_NOT_FOUND", 404)
        if current != item:
            raise AgentError("MEMORY_VERSION_CONFLICT", 409)
    return memory_support.public(item)


async def write(request, action, key, mid=None, version=0, content=None):
    svc, p = await actor(request)
    o = p.owner
    digest = fingerprint([action, mid, version, content])
    old = await svc.store.get(o, "memory", mid) if mid else None
    if old:
        await authorize(svc, p, old["content"]["scope"])
    if content:
        await authorize(svc, p, content["scope"])
    async with svc.store.transaction() as tx:
        return await _write_locked(
            tx,
            o,
            action,
            key,
            digest,
            mid,
            version,
            content,
            old,
            consolidate=svc.settings.memory_consolidation and svc.settings.background_memory,
        )


async def _write_locked(tx, o, action, key, digest, mid, version, content, old, *, consolidate=False):
    """Shared by the authorized HTTP writer and confirmed, self-scoped review decisions."""
    if prior := await tx.get(o, "memory_keys", key):
        if prior["digest"] != digest:
            raise AgentError("IDEMPOTENCY_CONFLICT", 409)
        return prior["receipt"]
    if content and content["scope"]["type"] == "TOPIC":
        if not await tx.get(o, "topics", content["scope"]["key"]):
            raise AgentError("MEMORY_NOT_FOUND", 404)
    if mid:
        if not old or (action == "UPDATE" and not visible(old)):
            raise AgentError("MEMORY_NOT_FOUND", 404)
        if old["version"] != version or old != await tx.get(o, "memory", mid):
            raise AgentError("MEMORY_VERSION_CONFLICT", 409)
        if action == "UPDATE" and not await memory_support.supported(tx, o, [old]):
            raise AgentError("MEMORY_NOT_FOUND", 404)
    conf = await settings(tx, o)
    conf["sequence"] += 1
    if action in {"UPDATE", "DELETE", "RESET"}:
        await memory_sources.invalidate(tx, o, mid)
    if action == "RESET":
        await chat_digest.clear(tx, o)
        # Preserve receipts and topic names. A delayed CREATE must not resurrect forgotten content.
        for name in (
            "memory",
            "memory_jobs",
            "memory_retry",
            memory_sources.ORIGINS,
            "memory_control",
            "java_projection",
        ):
            for k in await tx.scan(o, name):
                if name == "memory_jobs":
                    await tx.delete("_", "memory_pending", k)
                await tx.delete(o, name, k)
        conf["eraseEpoch"] += 1
        mid = str(UUID(int=0))
    elif action == "DELETE":
        await chat_digest.clear(tx, o)
        await tx.delete(o, "memory", mid)
        await tx.delete(o, memory_sources.ORIGINS, mid)
        conf["eraseEpoch"] += 1
    else:
        if not mid and version != 0:
            raise AgentError("INVALID_REQUEST")
        if conf["mode"] != "ON":
            raise AgentError("MEMORY_DISABLED")
        if content["expiresAt"] and datetime.fromisoformat(content["expiresAt"]) <= datetime.now(UTC):
            raise AgentError("INVALID_REQUEST")
        if action == "CREATE":
            check_capacity((await tx.scan(o, "memory")).values(), 1)
        version += 1
        mid = mid or str(uuid4())
        if action == "UPDATE":
            await tx.delete(o, memory_sources.ORIGINS, mid)
            for value in (old["content"], content):
                if value["scope"] == learning.SELF:
                    field = learning.field(value["kind"], value["text"])
                    await tx.put(o, "memory_control", field, {"sequence": conf["sequence"]})
        await tx.put(
            o,
            "memory",
            mid,
            dict(
                id=mid,
                version=version,
                sequence=conf["sequence"],
                content=content,
                createdAt=stamp(),
            ),
        )
    label = {"CREATE": "CREATED", "UPDATE": "UPDATED", "DELETE": "DELETED", "RESET": "RESET"}[action]
    receipt = dict(id=mid, version=version, sequence=conf["sequence"], action=label)
    await tx.put(o, "prefs", "memory", conf)
    if consolidate and content:
        from .memory_maintenance import schedule

        await schedule(tx, o, conf)
    await tx.put(o, "memory_keys", key, {"receipt": receipt, "digest": digest})
    return receipt


@router.post("/memories")
async def create(request: Request, body: Change, key: str = Key):
    return await write(
        request, "CREATE", key, None, body.expectedVersion, body.content.model_dump(mode="json")
    )


@router.patch("/memories/{id}")
async def update(request: Request, id: UUID, body: Change, key: str = Key):
    return await write(
        request, "UPDATE", key, str(id), body.expectedVersion, body.content.model_dump(mode="json")
    )


@router.delete("/memories/{id}")
async def delete(request: Request, id: UUID, expectedVersion: int, key: str = Key):
    if not 0 < expectedVersion < 2**63:
        raise AgentError("INVALID_REQUEST")
    return await write(request, "DELETE", key, str(id), expectedVersion)


@router.post("/memories/reset")
async def reset(request: Request, key: str = Key):
    return await write(request, "RESET", key)


@router.get("/runs/{runId}/memory")
async def used(request: Request, runId: UUID):
    from .message_visibility import Visibility

    svc, p = await actor(request)
    row = await svc.record(p, runId)
    refs = row["meta"].get("memoryRefs", [])
    # Historical references are stored with the run. Only show the precise version
    # that was actually consumed, never the current replacement or an erased copy.
    items = []
    seen = set()
    async with svc.store.transaction() as tx:
        # Java historyAllowed treats references as one permission boundary.
        # A revoked companion must not reveal any of the other selected text.
        allowed = bool(refs) and await Visibility(tx, p.owner).allowed(row) is not None
        for ref in refs:
            identity = ref["id"], ref["version"]
            if identity in seen:
                continue
            seen.add(identity)
            item = dict(id=ref["id"], version=ref["version"], initial=ref["initial"], available=False)
            if allowed and (entry := await tx.get(p.owner, "memory", ref["id"])):
                item.update(available=True, content=entry["content"])
            items.append(item)
        job = await tx.get(p.owner, "memory_jobs", str(runId))
    response = {"items": items}
    if job:
        response["jobs"] = [job_view(job, row["snapshot"])]
    if refs and "snapshotSequence" in refs[0]:
        response["snapshotSequence"] = refs[0]["snapshotSequence"]
    elif "memorySequence" in row:
        response["snapshotSequence"] = row["memorySequence"]
    return response


def job_view(job, snapshot):
    # EXTRACT runs locally. Preserve v2 aliases but never expose the internal
    # queue row wholesale. Older jobs don't have a creation timestamp.
    aliases = ("id", "runId", "epoch", "eraseEpoch", "status", "errorCode")
    return {
        **{key: job[key] for key in aliases if key in job},
        "job_id": job["id"],
        "run_id": job["runId"],
        "job_type": "EXTRACT",
        "state": "DEAD" if job["status"] == "FAILED" else job["status"],
        "attempts": job["attempts"],
        "model_calls": 0,
        "model_version": None,
        "error_code": job.get("errorCode"),
        "trace_id": snapshot["traceId"],
        "created_at": job.get("created_at"),
        "decision_counts": job.get("decision_counts", {}),
    }


@router.get("/runs/{runId}/memory-jobs")
async def jobs(request: Request, runId: UUID):
    svc, p = await actor(request)
    snapshot = await svc.owned(p, runId)
    job = await svc.store.get(p.owner, "memory_jobs", str(runId))
    return [job_view(job, snapshot)] if job else []


@router.post("/runs/{runId}/memory-jobs/{jobId}/retry")
async def retry(request: Request, runId: UUID, jobId: UUID, key: str = Key):
    svc, p = await actor(request)
    snapshot = await svc.owned(p, runId)
    job = await svc.store.get(p.owner, "memory_jobs", str(runId))
    if not job or job["id"] != str(jobId):
        if svc.bridge.base_url is None:
            raise AgentError("MEMORY_SOURCE_UNAVAILABLE")
        raise AgentError("MEMORY_NOT_FOUND", 404)
    async with svc.store.transaction() as tx:
        key_hash = fingerprint([str(runId), str(jobId)])
        if seen := await tx.get(p.owner, "memory_retry", key):
            if seen["hash"] != key_hash:
                raise AgentError("IDEMPOTENCY_CONFLICT", 409)
            return job_view(seen["result"], snapshot)
        if job["status"] != "FAILED" or job != await tx.get(p.owner, "memory_jobs", str(runId)):
            raise AgentError("INVALID_OPERATION_STATE")
        result = await extract(
            tx,
            p.owner,
            str(runId),
            job["epoch"],
            job["eraseEpoch"],
            job,
            consolidate=svc.settings.memory_consolidation and svc.settings.background_memory,
        )
        if not result:
            raise AgentError("INVALID_OPERATION_STATE")
        await tx.put(p.owner, "memory_retry", key, {"hash": key_hash, "result": result})
        return job_view(result, snapshot)


# Only complete, unquoted requests can take the private DIRECT path.
_OVERVIEW = re.compile(
    r"(?:请)?(?:你(?:都|还)?(?:了解|知道|认识|记得)我(?:吗|多少|什么|哪些信息)?"
    r"|你(?:还)?(?:对我(?:了解多少|有多少了解)|知道我是谁吗)"
    r"|关于我你(?:知道|了解|记得)(?:哪些|多少|什么)"
    r"|你(?:还)?(?:记得|记住|记录|保存)了?我(?:的)?(?:什么|哪些|多少|信息|资料|偏好|目标|事情|记忆)*"
    r"|我的(?:信息|资料|记忆|偏好|目标)(?:你知道多少|有哪些|是什么)?"
    r"|(?:查看|看看|显示|列出|说说)(?:一下)?(?:你记住的|我的)(?:个人)?(?:记忆|信息|资料|偏好|目标)|我是谁)"
)
_MANAGE = re.compile(
    r"(?:请|帮我|麻烦)?(?:删除|清空|修改|忘记|忘掉|更改|更正|更新)(?:我(?:的)?)?(?:全部|所有|关于我的)?"
    r"(?:个人)?(?:记忆|学校|名字|目标|偏好|姓名|个人信息)(?:(?:是|为|改成|改为|到|[：:，,]).*)?"
)
_CONTINUE = re.compile(r"(?:请)?(?:继续(?:查看|看)?|下一页|查看更多|还有呢|还有吗)")
_PAGE_SIZE = 3
_PAGE_LIMIT = 4096


async def _save_result(tx, owner, row, epochs):
    facts, proof = await memory_sources.source(tx, owner, row)
    if not facts:
        return Outcome(
            "请单独说明需要保存的内容，例如「请记住我的偏好：回答时先给例子」。本轮未保存。",
            route="DIRECT",
        )
    return Outcome(
        "已受理保存请求，请在本轮记忆整理中查看结果。",
        route="DIRECT",
        meta={"extract": epochs, "memorySource": proof},
    )


async def _compound(svc, task, metric):
    # Only a complete, independent day query can accompany a declaration.
    # The business service receives no preference text.
    result = await query.execute(svc, replace(task, message=metric))
    if result.clarification:
        result.clarification += " 本轮未保存记忆。"
        return result
    save = await _direct(svc, task)
    result.text += "\n" + save.text
    result.meta.update(save.meta)
    return result


def _literal(text):
    # The management panel renders plain text. Answers pass through Markdown.
    text = html.escape(" ".join(text.split()), quote=False)
    return re.sub(r"([\\\[\]()!`*_~|#$])", r"\\\1", text)


async def direct(svc, task):
    mixed = learning.split_metric(task.message)
    if mixed and not task.reply_to and learning.candidate(mixed[0], True):
        return await _compound(svc, task, mixed[1])
    return await _direct(svc, task)


async def _direct(svc, task):
    message = task.message.strip()
    q = message.rstrip("。？！!? ")
    if _MANAGE.fullmatch(q):
        return Outcome("请在「记忆」管理页核对后修改或删除条目，本轮未更改记忆。", route="DIRECT")
    if learning.NO.match(q.removeprefix("请")):
        return Outcome("本轮不会保存记忆。", route="DIRECT")
    previous = task.previous
    cursor = (
        previous.get("memoryPage")
        if previous.get("status") == "SUCCEEDED" and _CONTINUE.fullmatch(q)
        else None
    )
    pending = previous.get("memoryPending") if task.reply_to else None
    save = pending or learning.SAVE.fullmatch(message) or memory_sources.confirmation(q, previous)
    invite = (
        not task.context
        and (not task.reply_to or pending == "confirm")
        and not _OVERVIEW.fullmatch(q)
        and learning.standalone(message)
        and not sensitive(message)
        and not svc.model
        and not re.search(r"视频|弹幕|评论|反馈|报告|投稿|播放量", message)
    )
    if not (save or invite or cursor or _OVERVIEW.fullmatch(q)):
        return
    owner = task.principal.owner
    async with svc.store.transaction() as tx:
        conf = await settings(tx, owner)
        if conf["mode"] == "OFF":
            return Outcome("个人记忆已关闭，本轮不会使用或保存记忆。", route="DIRECT")
        row = await tx.get(owner, "runs", task.run_id)
        if not row or row["snapshot"]["sessionId"] != task.session_id:
            raise AgentError("RUN_NOT_FOUND", 404)
        epochs = [conf["consentEpoch"], conf["eraseEpoch"]]
        if row.get("memoryEpochs") != epochs:
            return Outcome("记忆设置或内容已变化，请重新发起请求。", route="DIRECT")
        if save or invite:
            if conf["mode"] != "ON":
                return Outcome("当前为只读模式，本轮未保存记忆。", route="DIRECT")
            if not pending and (kind := memory_sources.pending_kind(q)):
                return query.clarify(
                    "请补充一条希望保存的个人记忆原文。回复「取消」可放弃保存。", memoryPending=kind
                )
            if pending and learning.declined(message):
                return Outcome("已取消，本轮未保存记忆。", route="DIRECT")
            if invite and (not save or pending == "confirm"):
                return query.clarify(
                    "要将你刚才的原话保存到个人记忆吗？回复「是」或「取消」。", memoryPending="confirm"
                )
            return await _save_result(tx, owner, row, epochs)
        snapshot = row["memorySequence"]
        if snapshot != conf["sequence"]:
            return Outcome("记忆已发生变化，请重新发送「查看我的记忆」。", route="DIRECT")
        kind = "PREFERENCE" if "偏好" in q else "GOAL" if "目标" in q else None
        before, prefix = snapshot + 1, ""
        if cursor:
            if row["previous"] != previous["runId"]:
                raise AgentError("MEMORY_CONTEXT_CHANGED", 409)
            kind = cursor["kind"]
            if cursor["sequence"] == snapshot and cursor["epochs"] == epochs:
                before = cursor["before"]
            else:
                prefix = "记忆已发生变化，已从第一页重新开始。\n"
        entries = sorted(
            (
                item
                for item in (await tx.scan(owner, "memory")).values()
                if item["sequence"] < before
                and visible(item)
                and item["content"]["scope"] == {"type": "USER", "key": "self"}
                and (not kind or item["content"]["kind"] == kind)
            ),
            key=lambda item: -item["sequence"],
        )
        entries = await memory_support.supported(tx, owner, entries)
        guard = {"memoryOverview": [snapshot, *epochs]}
        if not entries:
            return Outcome(prefix + "当前没有符合条件的个人记忆。", route="DIRECT", meta=guard)
        text = prefix + "你保存过以下个人记忆：\n"
        refs = []
        meta = {"memoryRefs": refs, **guard}
        for entry in entries:
            line = "- " + _literal(entry["content"]["text"]) + "\n"
            if len(refs) == _PAGE_SIZE or len((text + line).encode()) > _PAGE_LIMIT - 100:
                if not refs:
                    return Outcome("该条记忆较长，请在「记忆」管理页查看原文。", route="DIRECT", meta=guard)
                meta["memoryPage"] = dict(sequence=snapshot, epochs=epochs, before=before, kind=kind)
                text += "\n还有更多条目，回复「继续查看」可翻页。"
                break
            text += line
            before = entry["sequence"]
            refs.append(
                dict(
                    id=entry["id"],
                    version=entry["version"],
                    initial=True,
                    consentEpoch=epochs[0],
                    snapshotSequence=snapshot,
                    overview=True,
                )
            )
        return Outcome(text.strip(), route="DIRECT", meta=meta)


async def extract(tx, owner, rid, epoch, erase, prior=None, *, consolidate=False):
    """Commit local user-sourced facts and their job in the caller's transaction."""
    row = await tx.get(owner, "runs", rid)
    if not row or row["snapshot"]["status"] != "SUCCEEDED":
        return
    explicit = bool(row["meta"].get("extract"))
    if explicit:
        facts, proof = await memory_sources.source(tx, owner, row)
        if not proof or proof != row["meta"].get("memorySource"):
            return
    else:
        fact = learning.candidate(row["request"]["message"], False)
        facts = [fact] if fact else []
    if not facts:
        return
    conf = await settings(tx, owner)
    if (
        (not explicit and (not conf["autoExtract"] or not row.get("allowAutoMemory")))
        or conf["mode"] != "ON"
        or epoch != conf["consentEpoch"]
        or erase != conf["eraseEpoch"]
    ):
        return
    old = await tx.get(owner, "memory_jobs", rid)
    if old != prior:
        return old
    for fact in facts:
        edited = await tx.get(owner, "memory_control", learning.field(*fact))
        if edited and edited["sequence"] > row["memorySequence"]:
            return
    job = prior or dict(
        id=str(uuid4()), runId=rid, epoch=epoch, eraseEpoch=erase, attempts=0, created_at=stamp()
    )
    job["attempts"] += 1
    try:
        if any(sensitive(text) for _, text in facts):
            raise ValueError
        contents = [
            Content(scope=Scope(type="USER", key="self"), kind=kind, text=text).model_dump(mode="json")
            for kind, text in facts
        ]
    except ValueError:
        job.update(status="FAILED", errorCode="INVALID_REQUEST")
    else:
        before = conf["sequence"]
        try:
            counts = await memory_sources.commit(tx, owner, row, conf, contents, explicit)
        except QuotaExceeded as exc:
            job.update(status="FAILED", errorCode=exc.code)
        else:
            if consolidate and conf["sequence"] > before:
                from .memory_maintenance import schedule

                await schedule(tx, owner, conf)
            job.pop("errorCode", None)
            job.update(status="SUCCEEDED", decision_counts=counts)
    await tx.put(owner, "memory_jobs", rid, job)
    return job


async def validate_refs(tx, owner, refs):
    conf = await settings(tx, owner)
    for ref in refs:
        item = await tx.get(owner, "memory", ref["id"])
        if (
            conf["mode"] == "OFF"
            or conf["consentEpoch"] != ref["consentEpoch"]
            or (ref.get("overview") and conf["sequence"] != ref["snapshotSequence"])
            or not item
            or item["version"] != ref["version"]
            or not visible(item)
            or not await memory_support.supported(tx, owner, [item])
        ):
            raise AgentError("MEMORY_CONTEXT_CHANGED", 409)


async def for_chat(svc, task):
    # Existing deployments share only self-scoped preferences. The separate
    # switch admits an exact named topic or an authorized current video.
    if not enabled() or not svc.settings.share_preferences or memory_recall.declined(task.message):
        return [], []
    p = task.principal
    scoped = svc.settings.scoped_preferences
    page = task.context.get("videoId") if scoped else None
    async with svc.store.transaction() as tx:
        conf = await settings(tx, p.owner)
        run = await tx.get(p.owner, "runs", task.run_id)
        if not run or conf["mode"] == "OFF":
            return [], []
        if run.get("memoryEpochs") != [conf["consentEpoch"], conf["eraseEpoch"]]:
            return [], []
        snapshot = run["memorySequence"]
        topics = listed_topics((await tx.scan(p.owner, "topics")).values()) if scoped else ()
        candidates = [
            item
            for item in (await tx.scan(p.owner, "memory")).values()
            if item["sequence"] <= snapshot and visible(item) and item["content"]["kind"] == "PREFERENCE"
        ]
        candidates = await memory_support.supported(tx, p.owner, candidates)
    index = None
    if svc.settings.memory_vectors and conf["mode"] == "ON":
        index = memory_vectors.Index(svc.store, p.owner, task.run_id, svc.settings)
    selected = await memory_recall.for_chat(
        task.message,
        page,
        topics,
        candidates,
        svc.settings,
        contextual=bool(task.context or task.reply_to),
        index=index,
    )
    preferences, refs = [], []
    for _, item in selected:
        ref = dict(
            id=item["id"],
            version=item["version"],
            initial=True,
            snapshotSequence=snapshot,
            consentEpoch=conf["consentEpoch"],
        )
        scope = item["content"]["scope"]
        if scope["type"] == "VIDEO":
            if not page or scope["key"] != page:
                raise AgentError("MEMORY_CONTEXT_CHANGED", 409)
            ref["videoId"] = scope["key"]
        preferences.append(item["content"]["text"])
        refs.append(ref)
    return preferences, refs
