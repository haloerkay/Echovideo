"""Observable memory API. Reads are version-checked, scoped and opt-in."""

import os
import re
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from .business import java_length, valid_id
from .contracts import AgentError
from .ledger import fingerprint, stamp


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
    expectedVersion: int = Field(ge=0, strict=True)
    content: Content


class Automatic(Input):
    expectedVersion: int = Field(ge=0, strict=True)
    enabled: bool = Field(strict=True)


class Mode(Input):
    expectedVersion: int = Field(ge=0, strict=True)
    mode: Literal["ON", "READ_ONLY", "OFF"]


class Topic(Input):
    name: str = Field(min_length=1, max_length=120)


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
        await tx.put(p.owner, "prefs", "memory", conf)
        return conf


@router.get("/memory-topics")
async def topics(request: Request):
    svc, p = await actor(request)
    return sorted((await svc.store.scan(p.owner, "topics")).values(), key=lambda t: t["name"].casefold())


@router.post("/memory-topics")
async def topic(request: Request, body: Topic):
    svc, p = await actor(request)
    name = body.name.strip()
    if not name or java_length(name) > 40 or re.search(r"[\x00-\x1f\x7f-\x9f]", name):
        raise AgentError("INVALID_REQUEST")
    # Reuse the first spelling and ID across concurrent retries.
    async with svc.store.transaction() as tx:
        for item in (await tx.scan(p.owner, "topics")).values():
            if item["name"].casefold() == name.casefold():
                return {"id": item["id"]}
        tid = str(uuid4())
        await tx.put(p.owner, "topics", tid, {"id": tid, "name": name})
        return {"id": tid}


def visible(item):
    expires = item["content"]["expiresAt"]
    return not expires or datetime.fromisoformat(expires) > datetime.now(UTC)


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
    terms = query.casefold().split()
    entries = [
        entry
        for entry in (await svc.store.scan(p.owner, "memory")).values()
        if entry["content"]["scope"] == scope
        and entry["sequence"] < beforeSequence
        and (not terms or any(term in entry["content"]["text"].casefold() for term in terms))
        and visible(entry)
    ]
    entries.sort(key=lambda e: e["sequence"], reverse=True)
    items = entries[:limit]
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
    return item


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
        if prior := await tx.get(o, "memory_keys", key):
            if prior["digest"] != digest:
                raise AgentError("IDEMPOTENCY_CONFLICT", 409)
            return prior["receipt"]
        if content and content["scope"]["type"] == "TOPIC":
            if not await tx.get(o, "topics", content["scope"]["key"]):
                raise AgentError("MEMORY_NOT_FOUND", 404)
        if mid:
            if not old:
                raise AgentError("MEMORY_NOT_FOUND", 404)
            if old["version"] != version or old != await tx.get(o, "memory", mid):
                raise AgentError("MEMORY_VERSION_CONFLICT", 409)
        conf = await settings(tx, o)
        conf["sequence"] += 1
        if action == "RESET":
            # Preserve receipts and topic names. A delayed CREATE must not resurrect forgotten content.
            for name in ("memory", "memory_jobs", "memory_retry"):
                for k in await tx.scan(o, name):
                    await tx.delete(o, name, k)
            conf["eraseEpoch"] += 1
            mid = str(UUID(int=0))
        elif action == "DELETE":
            await tx.delete(o, "memory", mid)
            conf["eraseEpoch"] += 1
        else:
            if not mid and version != 0:
                raise AgentError("INVALID_REQUEST")
            if conf["mode"] != "ON":
                raise AgentError("MEMORY_DISABLED")
            if content["expiresAt"] and datetime.fromisoformat(content["expiresAt"]) <= datetime.now(UTC):
                raise AgentError("INVALID_REQUEST")
            version += 1
            mid = mid or str(uuid4())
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
    svc, p = await actor(request)
    row = await svc.record(p, runId)
    refs = row["meta"].get("memoryRefs", [])
    # Historical references are stored with the run. Only show the precise version
    # that was actually consumed, never the current replacement or an erased copy.
    items = []
    seen = set()
    async with svc.store.transaction() as tx:
        conf = await settings(tx, p.owner)
        for ref in refs:
            identity = ref["id"], ref["version"]
            if identity in seen:
                continue
            seen.add(identity)
            entry = await tx.get(p.owner, "memory", ref["id"])
            item = dict(id=ref["id"], version=ref["version"], initial=ref["initial"], available=False)
            if entry and entry["version"] == ref["version"] and visible(entry) and conf["mode"] != "OFF":
                item.update(available=True, content=entry["content"])
            items.append(item)
    response = {"items": items}
    if refs and "snapshotSequence" in refs[0]:
        response["snapshotSequence"] = refs[0]["snapshotSequence"]
    elif "memorySequence" in row:
        response["snapshotSequence"] = row["memorySequence"]
    return response


@router.get("/runs/{runId}/memory-jobs")
async def jobs(request: Request, runId: UUID):
    svc, p = await actor(request)
    await svc.owned(p, runId)
    job = await svc.store.get(p.owner, "memory_jobs", str(runId))
    return [job] if job else []


@router.post("/runs/{runId}/memory-jobs/{jobId}/retry")
async def retry(request: Request, runId: UUID, jobId: UUID, key: str = Key):
    svc, p = await actor(request)
    await svc.owned(p, runId)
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
            return seen["result"]
        if job["status"] != "FAILED" or job != await tx.get(p.owner, "memory_jobs", str(runId)):
            raise AgentError("INVALID_OPERATION_STATE")
        result = await extract(tx, p, str(runId), job["epoch"], job["eraseEpoch"], job)
        if not result:
            raise AgentError("INVALID_OPERATION_STATE")
        await tx.put(p.owner, "memory_retry", key, {"hash": key_hash, "result": result})
        return result


async def extract(tx, p, rid, epoch, erase, prior=None):
    """Only explicit opt-in preference messages. Commit the job and its result atomically."""
    row = await tx.get(p.owner, "runs", rid)
    if not row or row["snapshot"]["status"] != "SUCCEEDED":
        return
    conf = await settings(tx, p.owner)
    if (
        not conf["autoExtract"]
        or conf["mode"] != "ON"
        or epoch != conf["consentEpoch"]
        or erase != conf["eraseEpoch"]
    ):
        return
    text = re.fullmatch(r"请?记住我的偏好[：: ]+(.+)", row["request"]["message"])
    if not text:
        return
    old = await tx.get(p.owner, "memory_jobs", rid)
    if old != prior:
        return old
    job = prior or dict(id=str(uuid4()), runId=rid, epoch=epoch, eraseEpoch=erase, attempts=0)
    job["attempts"] += 1
    try:
        value = Content(scope=Scope(type="USER", key="self"), kind="PREFERENCE", text=text[1])
    except ValueError:
        job.update(status="FAILED", errorCode="INVALID_REQUEST")
    else:
        conf["sequence"] += 1
        mid = str(uuid4())
        await tx.put(
            p.owner,
            "memory",
            mid,
            dict(
                id=mid,
                sequence=conf["sequence"],
                version=1,
                content=value.model_dump(mode="json"),
                createdAt=stamp(),
            ),
        )
        await tx.put(p.owner, "prefs", "memory", conf)
        job.pop("errorCode", None)
        job.update(status="SUCCEEDED")
    await tx.put(p.owner, "memory_jobs", rid, job)
    return job


async def validate_refs(tx, owner, refs):
    conf = await settings(tx, owner)
    for ref in refs:
        item = await tx.get(owner, "memory", ref["id"])
        if (
            conf["mode"] == "OFF"
            or conf["consentEpoch"] != ref["consentEpoch"]
            or not item
            or item["version"] != ref["version"]
            or not visible(item)
        ):
            raise AgentError("MEMORY_CONTEXT_CHANGED", 409)


async def for_chat(svc, task):
    # Existing deployments share only self-scoped preferences. The separate
    # switch admits an exact named topic or an authorized current video.
    if not enabled() or not svc.settings.share_preferences:
        return [], []
    p = task.principal
    scoped = svc.settings.scoped_preferences
    page = task.context.get("videoId") if scoped else None
    names = (
        {value.strip().casefold() for value in re.findall(r"#([^#\n]{1,40})#", task.message)}
        if scoped
        else set()
    )
    async with svc.store.transaction() as tx:
        conf = await settings(tx, p.owner)
        run = await tx.get(p.owner, "runs", task.run_id)
        if not run or conf["mode"] == "OFF":
            return [], []
        snapshot = run.get("memorySequence", 0)
        topics = (
            {t["id"] for t in (await tx.scan(p.owner, "topics")).values() if t["name"].casefold() in names}
            if names
            else set()
        )
        selected = []
        for item in (await tx.scan(p.owner, "memory")).values():
            content = item["content"]
            if item["sequence"] > snapshot or not visible(item) or content["kind"] != "PREFERENCE":
                continue
            scope = content["scope"]
            if scope == {"type": "USER", "key": "self"}:
                priority = 2
            elif scope["type"] == "TOPIC" and scope["key"] in topics:
                priority = 0
            elif page and scope == {"type": "VIDEO", "key": page}:
                priority = 1
            else:
                continue
            selected.append((priority, item))
    preferences, refs = [], []
    for priority, item in sorted(selected, key=lambda x: (x[0], -x[1]["sequence"]))[:4]:
        ref = dict(
            id=item["id"],
            version=item["version"],
            initial=True,
            snapshotSequence=snapshot,
            consentEpoch=conf["consentEpoch"],
        )
        if priority == 1:
            ref["videoId"] = page
        preferences.append(item["content"]["text"])
        refs.append(ref)
    return preferences, refs
