"""Authorized, bounded reads of older turns. Never resubmit a historical analysis."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from . import targets
from .business import MAX_LONG, java_length
from .contracts import AgentError, Outcome, Task
from .feedback import scope
from .feedback.reading import RANKED, RankedComments, original, original_text
from .feedback.snapshot import compact
from .feedback.stores import JOBS, load_chunks
from .feedback.workflow import collection_window
from .query import clarify
from .video.chat import period
from .video.playback import InvalidRange, bounds

_WINDOW = 50
GRANT_VERSION = 2
MAX_QUERY = 80
_MESSAGES = re.compile(
    r"(?:查看|回读|读取|回看|查找|搜索|查|看看)(?:本次|本会话|当前会话|我的)?(?:聊天|对话)(?:历史|记录)"
)
_REPORT = re.compile(
    r"(?:查看|回读|读取|回看|看看|打开|调出).{0,25}?(?:上次|上轮|上一轮|上份|上一份|历史|之前|那份|这份).{0,48}?(?:报告|分析结果)"
)
_ORDINAL = re.compile(r"第([1-9][0-9]{0,4}|[一二三四五六七八九十])个?主题")
_ORIGINAL = re.compile(r"[CD]:[1-9][0-9]{0,18}", re.IGNORECASE)
_TOPIC = re.compile(r"T[1-9][0-9]{0,5}", re.IGNORECASE)
_VIDEO_REPORT = re.compile(r"(?:画面|片段|内容|视频)\s*(?:的\s*)?(?:(?:分析)?报告|分析结果)")
_WRITTEN = re.compile(r"评论|热评|留言|弹幕")
_FEEDBACK_REPORT = re.compile(r"观众|反馈|主题|原文|原话|观察")
_REPORT_PATH = re.compile(r"/api/agent/runs/[^/\s]*/reports\b|/reports/rp_", re.I)
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_LINK = re.compile(
    rf"(?<![A-Za-z0-9_./:%\\-])/api/agent/runs/({_UUID})/reports/(rp_{_UUID})(?:/json)?"
    r"(?=$|[\s，。！？；、：）】》),!;\u4e00-\u9fff])"
)


def has_report_path(message):
    """A report path is a local selector, never a URL to fetch or a grant."""
    return bool(_REPORT_PATH.search(message))


def _link(message):
    matches = list(_LINK.finditer(message))
    if (
        len(matches) == 1
        and len(_REPORT_PATH.findall(message)) == 1
        and _LINK.search(scope.unquoted(message))
    ):
        return matches[0]
    return None


def _check_link(task, rid, aid):
    if has_report_path(task.message):
        link = _link(task.message)
        if not link or link.groups() != (rid, aid):
            raise AgentError("TASK_CONSTRAINT_VIOLATION")


def matches(message: str) -> bool:
    return bool(
        _MESSAGES.search(message) or (_REPORT.search(message) and not re.search("搜索|查找|关键词", message))
    )


async def _prior_ids(svc, task: Task) -> list[str]:
    session = await svc.store.get(task.principal.owner, "sessions", task.session_id)
    if not session or task.run_id not in session["runs"]:
        raise AgentError("SESSION_NOT_FOUND", 404)
    return session["runs"][: session["runs"].index(task.run_id)]


@dataclass(frozen=True)
class _VideoReport:
    run_id: str
    video_id: str
    interval: tuple[int, int] | None


def _control(message: str) -> str:
    """A title or a search term is not a selector for the source report."""
    message = _LINK.sub(" ", message)
    unquoted = scope.unquoted(message)
    if unquoted != message:
        return unquoted
    head, sep, tail = unquoted.partition("报告")
    return head + sep + re.sub(r"(?:搜索|搜一下|查找|关键词|提到|提及)[^，。？?]*", " ", tail, count=1)


@dataclass(frozen=True)
class _FeedbackFilter:
    sources: tuple[str, ...] | None = None
    visual: bool | None = None
    window: tuple[str, str] | None = None
    interval: tuple[int, int] | None = None

    @classmethod
    def parse(cls, task, message):
        selection = scope.parse(message)
        if selection.conflict:
            return None
        try:
            window = collection_window(task, message)
            # The collection window cannot establish when the document was written.
            if window and re.search(
                r"(?:天|周|月|日|号|点|\d)\s*(?:刚|所)?(?:生成|制作|创建|导出|写)", message
            ):
                return None
            return cls(
                selection.sources if not selection.sources or _WRITTEN.search(message) else None,
                selection.visual,
                window,
                bounds(message, feedback=window is not None),
            )
        except (AgentError, InvalidRange):
            return None

    def matches(self, job):
        request = job["request"]
        video = job.get("video") or {}
        return (
            (self.sources is None or tuple(request["sources"]) == self.sources)
            and (self.visual is None or bool(video) == self.visual)
            and (self.window is None or (request["start"], request["end"]) == self.window)
            and (self.interval is None or (video.get("startMs"), video.get("endMs")) == self.interval)
        )


async def latest_job(svc, task: Task, report: bool) -> dict | None:
    """Only feedback jobs can enter the model's feedback tools and keyword search."""
    source = await _latest_source(svc, task, report)
    return source if isinstance(source, dict) else None


async def _latest_source(svc, task: Task, report: bool) -> dict | _VideoReport | None:
    """Resolve a candidate only. Reauthorize before exposing any facts."""
    # Match the explicitly requested video before selecting a previous run.
    # Do not skip a denied candidate and fall back to an older version.
    link = _link(task.message)
    if not link and has_report_path(task.message):
        return None
    report = report or bool(link)
    message = _control(task.message)
    subject = targets.resolve(message, task.context.get("videoId"))
    if subject.conflict:
        raise AgentError("TASK_CONSTRAINT_VIOLATION")
    filters = _FeedbackFilter.parse(task, message) if report else _FeedbackFilter()
    if filters is None:
        return None
    search = bool(link and re.search("搜索|查找|搜一下|提到|提及", message))
    feedback_only = (
        not report
        or search
        or bool(filters.sources)
        or filters.window is not None
        or any(rx.search(message) for rx in (_FEEDBACK_REPORT, _TOPIC, _ORIGINAL))
    )
    interval = None if feedback_only else filters.interval
    video_only = filters.sources == () or interval is not None or bool(_VIDEO_REPORT.search(message))
    if video_only and feedback_only:
        return None
    prior = await _prior_ids(svc, task)
    if link and link[1] not in prior:
        return None
    # A concrete link needs one lookup, even if it predates the discovery window.
    for rid in [link[1]] if link else reversed(prior[-_WINDOW:]):
        if not feedback_only:
            row = await svc.store.get(task.principal.owner, "runs", rid)
            if not row or row["snapshot"]["status"] != "SUCCEEDED":
                continue
            vid = row["meta"].get("videoId")
            if subject.video_id and vid != subject.video_id:
                continue
            if "create_video_report" in row["tools"]:
                if link and (_report_receipt(row) != link[2] or link[0].endswith("/json")):
                    return None
                if interval and not any(
                    (facts.get("startMs"), facts.get("endMs")) == interval
                    for entry in row["evidence"]
                    if (facts := entry.get("videoContent"))
                ):
                    continue
                return _VideoReport(rid, vid, interval)
            if video_only or not any(e["type"] == "ARTIFACT_READY" for e in row["events"]):
                continue
        job = await svc.store.get(task.principal.owner, JOBS, rid)
        if not job or job["phase"] != "READY" or report and not job.get("artifact_id"):
            continue
        if job["job_id"] != rid:
            raise AgentError("STORAGE_CORRUPT")
        if link and job.get("artifact_id") != link[2]:
            return None
        if subject.video_id and str(job["request"]["videoId"]) != subject.video_id:
            continue
        if not filters.matches(job):
            continue
        if (await svc.owned(task.principal, rid))["status"] == "SUCCEEDED":
            return job
    return None


def _report_receipt(row):
    receipts = [event["data"] for event in row["events"] if event["type"] == "ARTIFACT_READY"]
    if len(receipts) != 1:
        raise AgentError("RESULT_NOT_FOUND", 404)
    receipt = receipts[0]
    aid, rid = receipt.get("artifact_id"), row["snapshot"]["runId"]
    if (
        not isinstance(aid, str)
        or not re.fullmatch(r"rp_[0-9a-f-]{36}", aid)
        or receipt.get("media_type") != "text/html"
        or receipt.get("url") != f"/api/agent/runs/{rid}/reports/{aid}"
    ):
        raise AgentError("RESULT_NOT_FOUND", 404)
    return aid


async def _open_video_report(svc, task, source):
    """Reopen the delivered document by its receipt, never by a URL from chat."""
    rid, vid, p = source.run_id, source.video_id, task.principal
    row = await svc.record(p, rid)
    snap, meta = row["snapshot"], row["meta"]
    if (
        (snap["sessionId"], snap["runId"], snap["status"]) != (task.session_id, rid, "SUCCEEDED")
        or not vid
        or meta.get("videoId") != vid
        or not meta.get("readable")
    ):
        raise AgentError("RESULT_NOT_FOUND", 404)
    aid = _report_receipt(row)
    _check_link(task, rid, aid)
    artifact = await svc.artifact(p, rid, aid)
    eid = artifact.get("evidenceId")
    evidence = next((e for e in row["evidence"] if e["id"] == eid and e["runId"] == rid), {})
    facts = evidence.get("videoContent") or {}
    owner = evidence.get("owner") or {}
    version = facts.get("sourceVersion")
    if (
        artifact.get("mediaType") != "text/html"
        or eid not in snap["answer"]["evidenceIds"]
        or (owner.get("tenantId"), owner.get("userId")) != (p.tenant, p.user)
        or int(vid) not in owner.get("readableVideoIds", [])
        or facts.get("videoId") != int(vid)
        or (source.interval and (facts.get("startMs"), facts.get("endMs")) != source.interval)
        or not version
        or meta.get("videoEvidence") != {"videoId": vid, "sourceVersion": version}
    ):
        raise AgentError("RESULT_NOT_FOUND", 404)
    if task.context.get("sourceVersion", version) != version:
        raise AgentError("VIDEO_VERSION_CHANGED", 409)
    url = f"/api/agent/runs/{rid}/reports/{aid}"
    page = {
        "source_run_id": rid,
        "source_evidence_id": eid,
        "artifact_id": aid,
        "historical": True,
        "freshness": "SOURCE_SNAPSHOT_ONLY",
        "request": {key: facts[key] for key in ("videoId", "startMs", "endMs")},
        "sourceVersion": version,
        "url": url,
    }
    return Outcome(
        f"视频 {vid} 的历史视频内容报告，播放范围 {period(facts)}。\n[查看 HTML 报告]({url})（需登录鉴权）",
        tools=["read_report"],
        evidence=[_report_lookup(page)],
        meta={"videoId": vid, "readable": True, "videoEvidence": meta["videoEvidence"]},
    )


def _report_lookup(page):
    return {
        "id": "ev_" + uuid4().hex,
        "lookup": {
            "kind": "resource-lookup-v1",
            "operation": "read_report",
            "videoIds": [page["request"]["videoId"]],
            "readAt": datetime.now(UTC).isoformat(),
            "data": page,
        },
    }


def _memory_grants(meta, grants):
    for ref in meta.get("memoryRefs", []):
        if "videoId" in ref:
            grant = targets.VideoAccess(ref["videoId"], readable=True).metadata()
            grants[compact(grant)] = grant


async def authorized_meta(svc, principal, row):
    """Recheck the complete dependency set, including pre-upgrade history copies."""
    meta = row["meta"]
    snap = row["snapshot"]
    if (
        snap["status"] == "SUCCEEDED"
        and "read_history" in row.get("tools", [])
        and meta.get("historyGrantVersion") != GRANT_VERSION
    ):
        # Older copies did not persist the cursor or which messages were quoted.
        # Conservatively require all scoped preferences in the same session prefix.
        # Reject incomplete or oversized lineages rather than guess from answer text.
        sid = snap["sessionId"]
        n = snap["turnSeq"] - 1
        grants = {compact(g): g for g in meta.get("historyAccess", [])}
        async with svc.store.transaction() as tx:
            session = await tx.get(principal.owner, "sessions", sid)
            if not session or not 1 <= n <= _WINDOW or session["runs"][n : n + 1] != [snap["runId"]]:
                raise AgentError("FORBIDDEN", 403)
            for i, rid in enumerate(session["runs"][:n], 1):
                source = (
                    await tx.history_source(principal.owner, rid)
                    if tx.normalized
                    else await tx.get(principal.owner, "runs", rid)
                )
                s = source["snapshot"] if source else {}
                if (s.get("runId"), s.get("sessionId"), s.get("turnSeq")) != (rid, sid, i):
                    raise AgentError("FORBIDDEN", 403)
                _memory_grants(source["meta"], grants)
        meta = {**meta, "historyAccess": list(grants.values())}
    await svc.check_meta(principal, meta)
    return meta


async def read_history(
    svc, task: Task, before=MAX_LONG, limit=4, query="", *, floor=0, grants=None, memory_grants=None
) -> dict:
    from .message_visibility import Visibility, extend, guarded

    if type(before) is not int or not 1 <= before <= MAX_LONG:
        raise AgentError("INVALID_CURSOR")
    if (
        type(limit) is not int
        or not 1 <= limit <= 10
        or not isinstance(query, str)
        or java_length(query) > MAX_QUERY
        or query
        and not query.strip()
    ):
        raise AgentError("INVALID_ARGUMENTS")
    ids = await _prior_ids(svc, task)
    cursor = min(before, 2 * len(ids) + 1)
    window = []
    seen = set()
    protected = {}
    # Each turn has at most two messages, with the user at 2n-1 and assistant at 2n.
    for index in range(cursor // 2 - 1, -1, -1):
        if len(window) == _WINDOW or 2 * index + 2 < floor:
            break
        rid = ids[index]
        try:
            row = await svc.record(task.principal, rid)
        except AgentError as exc:
            if exc.code != "FORBIDDEN":
                raise
            # Count the redacted turn against the work bound, never search hidden text.
            window.append((2 * index + 1, None, None))
            continue
        if row["snapshot"]["sessionId"] != task.session_id or row["snapshot"]["turnSeq"] != index + 1:
            raise AgentError("STORAGE_CORRUPT")
        for msg in reversed(row["messages"]):
            seq = msg["sequence"]
            if seq >= cursor or seq < floor or len(window) == _WINDOW:
                continue
            role = msg["role"].lower()
            if (
                msg["runId"] != rid
                or not msg["id"]
                or msg["id"] in seen
                or role not in ("user", "assistant")
                or seq != 2 * index + 1 + int(role == "assistant")
                or window
                and seq >= window[-1][0]
            ):
                raise AgentError("STORAGE_CORRUPT")
            seen.add(msg["id"])
            if role == "assistant" and guarded(row):
                protected[rid] = row
            window.append((seq, msg, row["meta"]))
    proofs = {}
    if protected:
        async with svc.store.transaction() as tx:
            check = Visibility(tx, task.principal.owner)
            for rid, row in protected.items():
                proofs[rid] = await check.allowed(row)
    needle = query.lower()
    # Exclude erased answers before matching. Even a hit count would reveal
    # whether a given word occurred in a revoked memory.
    hits = [
        (seq, msg, meta)
        for seq, msg, meta in window
        if msg
        and (msg["role"].lower() == "user" or proofs.get(msg["runId"], []) is not None)
        and needle in msg["text"].lower()
    ]
    page = []
    for seq, msg, meta in reversed(hits[:limit]):
        text = msg["text"]
        encoded = text.encode("utf-16-le")
        page.append(
            {
                "role": msg["role"].lower(),
                "text": encoded[:3200].decode("utf-16-le", errors="ignore"),
                "run_id": msg["runId"],
                "sequence": seq,
                "truncated": len(encoded) > 3200,
            }
        )
        if memory_grants is not None and msg["role"].lower() == "assistant":
            extend(memory_grants, proofs.get(msg["runId"], []))
        if grants is not None:
            _memory_grants(meta, grants)
            for grant in meta.get("historyAccess", []):
                grants[compact(grant)] = grant
            if access := targets.VideoAccess.from_metadata(meta):
                grant = access.metadata()
                if meta.get("videoEvidence"):
                    grant["videoEvidence"] = meta["videoEvidence"]
                grants[compact(grant)] = grant
    # Retain any matches that were examined but not returned.
    more_matches = len(hits) > limit
    next_before = hits[limit - 1][0] if more_matches else window[-1][0] if window else 0
    if next_before <= floor:
        next_before = 0
    return {
        "messages": page,
        "next_before": next_before,
        "more_available": more_matches or len(window) == _WINDOW and next_before > 0,
    }


async def authorized_source(svc, task, rid, eid, aid):
    p = task.principal
    _check_link(task, rid, aid)
    if rid not in await _prior_ids(svc, task):
        raise AgentError("RESULT_NOT_FOUND", 404)
    row = await svc.record(p, rid)
    snap = row["snapshot"]
    job = await svc.store.get(p.owner, JOBS, rid)
    if (
        snap["sessionId"] != task.session_id
        or snap["status"] != "SUCCEEDED"
        or snap["runId"] != rid
        or not job
        or job["job_id"] != rid
        or job["phase"] != "READY"
        or job["evidence_id"] != eid
        or eid not in snap["answer"]["evidenceIds"]
    ):
        raise AgentError("RESULT_NOT_FOUND", 404)
    evidence = next((e for e in row["evidence"] if e["id"] == eid and e["runId"] == rid), None)
    facts = (evidence or {}).get("feedback") or {}
    owner = (evidence or {}).get("owner") or {}
    request = job["request"]
    vid = str(request["videoId"])
    if (
        facts.get("jobId") != rid
        or facts.get("request") != request
        or (owner.get("tenantId"), owner.get("userId")) != (p.tenant, p.user)
        or int(vid) not in owner.get("videoIds", [])
        or row["meta"].get("videoId") != vid
    ):
        raise AgentError("RESULT_NOT_FOUND", 404)
    message = _control(task.message)
    requested = targets.resolve(message, task.context.get("videoId"))
    if requested.conflict or (requested.video_id and requested.video_id != vid):
        raise AgentError("TASK_CONSTRAINT_VIOLATION")
    if "报告" in message or has_report_path(task.message):
        filters = _FeedbackFilter.parse(task, message)
        if not filters or not filters.matches(job):
            raise AgentError("TASK_CONSTRAINT_VIOLATION")
    await targets.VideoAccess(vid).require(svc.bridge, p)
    version = (job.get("video") or {}).get("sourceVersion") or job.get("required_version")
    if version and task.context.get("sourceVersion", version) != version:
        raise AgentError("VIDEO_VERSION_CHANGED", 409)
    if aid or job.get("artifact_id"):
        if (
            not aid
            or aid != job.get("artifact_id")
            or aid != facts.get("artifactId")
            or aid != _report_receipt(row)
        ):
            raise AgentError("RESULT_NOT_FOUND", 404)
        artifact = await svc.artifact(p, rid, aid)
        # Rendering may add peak thumbnails to the original vision result.
        video = dict(job["report"].get("videoDetails") or {})
        video.pop("peakFrames", None)
        if (
            artifact.get("evidenceId") != eid
            or artifact.get("mediaType") != "text/html"
            or job["report"]["topics"] != facts.get("topics")
            or job["report"]["scope"] != facts.get("scope")
            or video != (job.get("video") or {})
            or version
            and row["meta"].get("videoEvidence") != {"videoId": vid, "sourceVersion": version}
        ):
            raise AgentError("RESULT_NOT_FOUND", 404)
    rows, _ = await load_chunks(svc.store, p.owner, job, facts=facts)
    await svc.require_replay(p, row)
    generated = next(event["at"] for event in row["events"] if event["type"] == "ANSWER")
    return facts, rows, generated


def _page(items, offset, limit):
    end = min(len(items), offset + min(10, limit))
    return {"items": items[offset:end], "next_offset": end, "complete": end == len(items)}


async def read_result(
    svc,
    task,
    run_id,
    result_id,
    *,
    artifact_id=None,
    section="summary",
    offset=0,
    limit=None,
    topic_id=None,
    original_id=None,
) -> dict:
    """Page the actual delivery behind a previously resolved, same-session reference."""
    if limit is None:
        limit = 2048 if section == "original_text" else 10
    if (
        type(offset) is not int
        or not 0 <= offset <= 2147483647
        or type(limit) is not int
        or not 1 <= limit <= 4096
    ):
        raise AgentError("INVALID_ARGUMENTS")
    facts, rows, generated = await authorized_source(svc, task, run_id, result_id, artifact_id)
    return project_result(
        facts,
        rows,
        generated,
        run_id,
        result_id,
        artifact_id,
        section=section,
        offset=offset,
        limit=limit,
        topic_id=topic_id,
        original_id=original_id,
    )


def project_result(
    facts,
    rows,
    generated,
    run_id,
    result_id,
    artifact_id,
    *,
    section="summary",
    offset=0,
    limit=10,
    topic_id=None,
    original_id=None,
):
    """Pure projection from an already authorized, frozen snapshot."""
    request = facts["request"]
    topics = facts.get("topics", [])
    topic = next((item for item in topics if item["id"] == topic_id), None)
    if topic_id is not None and topic is None:
        raise AgentError("RESULT_NOT_FOUND", 404)
    if section == "summary":
        content = {k: facts[k] for k in ("summary", "method", "counts", "scope", "status") if k in facts}
    elif section in ("topics", "observations"):
        keys = ("id", "title", "observation", "recommendation", "commentCount", "danmakuCount")
        items = [{k: t[k] for k in keys} for t in ([topic] if topic else topics)]
        content = _page(items, offset, limit)
    elif section == "children" and topic:
        content = _page([], offset, limit)  # Current reports contain a single level of topics.
    elif section == "originals" and not topic and facts.get("protocol") == RANKED:
        page = RankedComments(rows, min(limit, 10)).read(offset, min(limit, 10))
        end = min(len(rows), offset + len(page))
        content = {
            "items": [{**original(u), "text": u.text[:300]} for u in page],
            "next_offset": end,
            "complete": end == len(rows),
        }
    elif section == "originals" and topic:
        members = set(topic["members"])
        items = [
            {"id": u.id, "text": u.text[:300], "truncated": len(u.text) > 300}
            for u in rows
            if u.id in members
        ]
        content = _page(items, offset, limit)
    elif section == "original_text" and original_id and (topic or not artifact_id):
        content = original_text(rows, original_id, offset, limit, members=topic["members"] if topic else None)
    else:
        raise AgentError("INVALID_ARGUMENTS")
    cutoff = (datetime.fromisoformat(request["end"]) - timedelta(microseconds=1)).date().isoformat()
    result = {
        "source_run_id": run_id,
        "source_evidence_id": result_id,
        "artifact_id": artifact_id,
        "historical": True,
        "freshness": "SOURCE_SNAPSHOT_ONLY",
        "section": section,
        "generated_at": generated,
        "data_as_of": facts["dataAsOf"],
        "data_cutoff_date": cutoff,
        "request": request,
        "topic_id": topic_id,
        "content": content,
        "demo": facts["demo"],
    }
    if len(compact(result)) > 32768:
        raise AgentError("RESULT_TOO_LARGE")
    return result


async def read_report(svc, task, run_id, artifact_id, section="summary", offset=0, limit=10):
    if (
        section not in ("summary", "topics", "observations")
        or not 0 <= offset <= 100000
        or not 1 <= limit <= 10
        or not re.fullmatch(r"rp_[0-9a-f-]{36}", artifact_id)
    ):
        raise AgentError("INVALID_ARGUMENTS")
    _check_link(task, run_id, artifact_id)
    artifact = await svc.artifact(task.principal, run_id, artifact_id)
    return await read_result(
        svc,
        task,
        run_id,
        artifact.get("evidenceId"),
        artifact_id=artifact_id,
        section=section,
        offset=offset,
        limit=limit,
    )


def _title(page):
    vid = page["request"]["videoId"]
    prefix = "【模拟数据】" if page["demo"] else ""
    return f"{prefix}视频 {vid} 的历史快照，数据截止 {page['data_cutoff_date']}（上海时间）。"


def _render(page):
    title = _title(page)
    data = page["content"]
    if page["section"] == "summary":
        counts = data["counts"]
        body = data.get("summary") or f"评论 {counts['comments']} 条，弹幕 {counts['danmaku']} 条。"
    elif page["section"] == "original_text":
        body = f"{data['id']} · {data['text']}"
    elif page["section"] == "originals":
        body = "\n".join(f"{r['id']} · {r['text']}" for r in data["items"])
    else:
        body = "\n".join(f"{r['id']} · {r['title']}\n{r['observation']}" for r in data["items"])
    return title + "\n" + (body or "此页没有更多内容。")


async def execute(svc, task: Task) -> Outcome:
    message = task.message.strip()
    link = _link(message)
    if has_report_path(message):
        if not link or task.reply_to or _MESSAGES.search(message):
            return clarify("请单独提供当前会话中一份报告的站内路径。")
        message = _LINK.sub(" ", message)
    if match := _MESSAGES.search(message):
        needle = message[match.end() :].strip(' ，。？?：:「」“”"')
        if java_length(needle) > MAX_QUERY or "\x00" in needle:
            return clarify("请缩短聊天记录的搜索词，最多 80 个字符，部分符号按两个字符计算。")
        grants = {}
        memory_grants = {}
        data = await read_history(svc, task, query=needle, grants=grants, memory_grants=memory_grants)
        if not data["messages"]:
            return clarify("在当前会话可见的历史消息中没有找到匹配内容。")
        text = "\n".join(
            ("你" if r["role"] == "user" else "助手") + " · " + r["text"] + ("…" if r["truncated"] else "")
            for r in data["messages"]
        )
        access = list(grants.values())
        return Outcome(
            text,
            tools=["read_history"],
            meta={
                "historyGrantVersion": GRANT_VERSION,
                "historyAccess": access,
                "historyMemory": list(memory_grants.values()),
                "nextBefore": data["next_before"],
            },
        )

    # Resolve by delivered job. A pasted path must match its original receipt.
    job = await _latest_source(svc, task, report="报告" in message or bool(link))
    if isinstance(job, _VideoReport):
        return await _open_video_report(svc, task, job)
    if not job:
        return clarify("当前会话没有匹配的报告或分析结果。")
    rid = job["job_id"]
    aid = job.get("artifact_id")
    if link and re.search("搜索|查找|搜一下|提到|提及", scope.unquoted(message)):
        from .feedback.workflow import search_history

        return await search_history(svc, task, job, message)
    topic = _TOPIC.search(message)
    quote = _ORIGINAL.search(message)
    position = _ORDINAL.search(message)
    section = (
        "original_text"
        if quote
        else "originals"
        if "原文" in message or "原话" in message
        else "observations"
        if "观察" in message
        else "topics"
        if topic or "主题" in message
        else "summary"
    )
    offset = 0
    if position:
        raw = position[1]
        offset = int(raw) - 1 if raw.isdecimal() else "一二三四五六七八九十".index(raw)
    topic_id = topic[0].upper() if topic else None
    ranked = bool(job.get("ranked_read")) and not aid and section == "originals"
    if (
        section in ("original_text", "originals")
        and not topic_id
        and (aid or section == "originals")
        and not ranked
    ):
        if not position:
            return clarify("请提供报告中的主题编号，例如“查看上次报告 T1 的原文”。")
        topics = (job.get("report") or {}).get("topics", [])
        if offset >= len(topics):
            raise AgentError("RESULT_NOT_FOUND", 404)
        topic_id, offset = topics[offset]["id"], 0
    page = await read_result(
        svc,
        task,
        rid,
        job["evidence_id"],
        artifact_id=aid,
        section=section,
        offset=offset,
        limit=1 if position and (section in ("topics", "observations") or ranked) else None,
        topic_id=topic_id,
        original_id=quote[0].upper() if quote else None,
    )
    vid = page["request"]["videoId"]
    tools = ["read_report"] if aid else []
    if not aid or section.startswith("original"):
        tools.append("read_result")
    fact = _report_lookup(page) if aid else {"id": "ev_" + uuid4().hex, "feedback": page}
    meta = {"videoId": str(vid), "feedbackRunId": rid, "sourceEvidenceId": job["evidence_id"]}
    if version := (job.get("video") or {}).get("sourceVersion") or job.get("required_version"):
        meta["videoEvidence"] = {"videoId": str(vid), "sourceVersion": version}
    text = _render(page)
    if link:
        text += f"\n[查看原报告](/api/agent/runs/{rid}/reports/{aid})（需登录鉴权）"
    return Outcome(
        text,
        tools=tools,
        evidence=[fact],
        meta=meta,
    )
