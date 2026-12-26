"""Check all 49 Java controller operations over ASGI, including successful responses.

Use the original Java records as the field oracle. Explicitly name compatibility
extensions and Jackson omissions, so accepting extra/missing fields isn't implicit.
"""

import asyncio
import hashlib
import json
import re
from functools import cache
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from test_feedback_workflow import LIVE, Bridge, client

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.video.bridge import video
from echoagent.video.notes import NotesWorker

JAVA = Path(__file__).resolve().parents[2] / "EchoVideo/agent/src/main/java/com/tianmu/agent"
API = "/api/agent"
UUID = "00000000-0000-4000-8000-000000000001"
VERSION = "b" * 64
QUERY = {"sourceVersion": VERSION, "mode": "CURRENT", "anchorMs": 45000}
CONTENT = {"kind": "PREFERENCE", "scope": {"type": "USER", "key": "self"}, "text": "请简短回答"}


def operation(method, path):
    return method.upper() + " " + re.sub(r"\{[^}]+\}", "{}", path)


def controllers():
    result = {}
    for path in sorted((JAVA / "api").glob("*Controller.java")):
        source = path.read_text("utf-8")
        base = re.search(r'@RequestMapping\("([^"]+)"\)', source)[1]
        assert base.startswith(API)
        for method, suffix in re.findall(
            r'@(Get|Put|Post|Patch|Delete)Mapping(?:\((?:value\s*=\s*)?"([^"]*)"[^)]*\))?', source
        ):
            key = operation(method, base.removeprefix(API) + suffix)
            assert key not in result
            result[key] = path.stem.removesuffix("Controller")
    return result


ROUTES = controllers()


@cache
def fields(record):
    file, name = record.split(".")
    source = (JAVA / (file + ".java")).read_text("utf-8")
    params = re.search(r"\brecord\s+" + name + r"\s*\((.*?)\)\s*\{", source, re.S)[1]
    params = re.sub(r"@[\w.]+(?:\([^)]*\))?\s*", "", params)
    while re.search(r"<[^<>]+>", params):
        params = re.sub(r"<[^<>]+>", "", params)
    return {param.split()[-1] for param in params.split(",")}


def dto(value, record, *, extra="", omitted=""):
    assert isinstance(value, dict)
    expected = fields(record)
    assert set(omitted.split()) <= expected
    assert set(value) == (expected - set(omitted.split())) | set(extra.split()), record


def private(response):
    assert re.fullmatch("[0-9a-f]{32}", response.headers["x-trace-id"])
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_java_matrix_is_exhaustive():
    actual = {
        operation(method, path.removeprefix(API)): info
        for path, methods in build_app(Settings()).openapi()["paths"].items()
        if path.startswith(API + "/")
        for method, info in methods.items()
    }
    assert len(ROUTES) == 49
    assert actual.keys() == ROUTES.keys()
    assert {route for route, info in actual.items() if "requestBody" in info} == BODIES.keys()
    groups = [name for names, _ in SCENARIOS for name in names.split()]
    assert len(groups) == len(set(groups)) == 14
    assert set(groups) == set(ROUTES.values())


# Use valid bodies, required headers and cursors even on unauthenticated requests.
BODIES = {
    "POST /runs": {"message": "你好"},
    "POST /runs/{}/creator-draft/confirm": {"items": []},
    "POST /videos/{}/notes": {"sourceVersion": VERSION},
    "POST /videos/{}/transcript/query": QUERY,
    "POST /videos/{}/transcript/citation": {"context": QUERY, "citationId": "citation"},
    "PUT /memory-settings/automatic": {"expectedVersion": 0, "enabled": True},
    "PATCH /memory-settings": {"expectedVersion": 0, "mode": "ON"},
    "POST /memory-topics": {"name": "测试"},
    "POST /memories": {"expectedVersion": 0, "content": CONTENT},
    "PATCH /memories/{}": {"expectedVersion": 1, "content": CONTENT},
}


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def anonymous():
    async with client() as (http, _):
        del http.headers["Authorization"]
        yield http


def example(route):
    method, path = route.split()
    path = path.replace("/videos/{}", "/videos/1001")
    path = path.replace("/trace-payloads/{}/{}/{}/{}", "/trace-payloads/" + "1" * 16 + "/output/1/" + VERSION)
    path = path.replace("/traces/{}", "/traces/" + VERSION[:32])
    return method, API + path.replace("{}", UUID)


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize("route", sorted(ROUTES))
async def test_every_operation_rejects_missing_credentials(route, anonymous):
    params = {
        "GET /videos/mine/history": {"beforeVideoId": "1002"},
        "DELETE /memories/{}": {"expectedVersion": 1},
    }.get(route)
    response = await anonymous.request(
        *example(route), params=params, json=BODIES.get(route), headers={"Idempotency-Key": "test"}
    )
    private(response)
    assert response.status_code == 401, response.text
    assert response.headers["content-type"].startswith("application/json")
    error = response.json()
    assert set(error) == {"code", "message"}
    controller = (JAVA / "api" / f"{ROUTES[route]}Controller.java").read_text("utf-8")
    assert error["code"] == "UNAUTHORIZED"
    assert {error["message"]} == set(re.findall(r'"UNAUTHORIZED",\s*"([^"]+)"', controller))


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize("route", sorted(BODIES))
async def test_all_request_bodies_map_validation_errors_to_400(route, anonymous):
    response = await anonymous.request(
        *example(route),
        json={**BODIES[route], "unrecognized": "do-not-echo"},
        headers={"Authorization": "Bearer demo", "Idempotency-Key": "validation"},
    )
    private(response)
    assert response.status_code == 400 and "do-not-echo" not in response.text
    error = response.json()
    assert set(error) == {"code", "message"}
    assert error["code"] == "INVALID_REQUEST" and error["message"].strip()


class Wire:
    """Record the exact successful methods and paths each scenario exercised."""

    def __init__(self):
        self.seen = set()

    async def __call__(
        self, http, method, path, *, status=200, media="application/json", raw=False, **kwargs
    ):
        response = await http.request(method, API + path, **kwargs)
        assert response.status_code == status, (path, response.text)
        private(response)
        keys = [key for key in ROUTES if re.fullmatch(key.replace("{}", r"[^/]+"), method + " " + path)]
        assert len(keys) == 1
        self.seen.add(keys[0])
        if media is None:
            assert response.content == b""
            return
        assert response.headers["content-type"].split(";")[0] == media
        if media != "application/json" or raw:
            return response
        data = response.json()
        if method == "POST" and path == "/runs":
            assert response.headers["location"] == API + "/runs/" + data["runId"]
            assert response.headers["x-trace-id"] == data["traceId"]
        return data

    async def run(self, http, svc, message):
        body = {"message": message, "context": {"videoId": "1001"}}
        initial = await self(http, "POST", "/runs", status=202, json=body)
        dto(initial, "core/AgentTypes.Snapshot")
        assert initial["answer"] is None and initial["errorCode"] is None
        rid = initial["runId"]
        if worker := svc.inflight.get(rid):
            await worker
        snap = await self(http, "GET", "/runs/" + rid)
        dto(snap, "core/AgentTypes.Snapshot")
        assert snap["traceId"] == initial["traceId"]
        return snap


async def discovery(wire, _):
    def respond(request):
        assert request.method == "GET" and request.url.path == "/v1/models"
        return httpx.Response(200, json={"data": [{"id": "fixture", "context_window": 4096}]})

    config = Settings(
        model_name="fixture",
        model_token="fixture",
        model_url="https://model.invalid/v1",
        model_discovery=True,
    )
    async with client(config, respond) as (http, _):
        [choice] = await wire(http, "GET", "/models")
        dto(choice, "model/RuntimeModelCatalog.Choice")
        [metadata] = await wire(http, "GET", "/models/metadata")
        dto(metadata, "model/ModelMetadataPort.Metadata")
        assert metadata["model"] == choice["model"] == "fixture"
        assert metadata["contextWindow"] == 4096 and metadata["maxOutputTokens"] is None
        assert await wire(http, "GET", "/capabilities", params={"videoId": "1001"}) == {
            "chat": True,
            "creatorTools": True,
            "videoContext": True,
        }
        assert await wire(http, "GET", "/videos/1001/access") == {"videoId": "1001", "allowed": True}
        for path, params in (
            ("/videos/mine", {"limit": 1}),
            ("/videos/mine/history", {"beforeVideoId": "1002"}),
        ):
            page = await wire(http, "GET", path, params=params)
            dto(page, "query/VideoSearchPort.Page")
            [item] = page["items"]
            dto(item, "query/VideoSearchPort.Candidate")
            assert isinstance(item["videoId"], str) and type(item["durationMs"]) is int


async def runtime(wire, _):
    async with client() as (http, svc):
        snap = await wire.run(http, svc, "视频1001昨天有多少条弹幕？")
        assert snap["status"] == "SUCCEEDED" and snap["clarification"] is None
        # Vue receives a receipt-backed task projection. No Java runtime scope
        # or model config is inferred from the public Python policy hash.
        dto(snap["executionPolicy"], "core/ExecutionPolicySnapshot.ExecutionPolicySnapshot", omitted="model")
        dto(
            snap["task"],
            "core/TaskTypes.PreparedTask",
            omitted="query businessDate scope preparation resourceVersions allowedTools deadline maxModelCalls policyHash",
        )
        dto(snap["task"]["specification"], "core/TaskTypes.Specification", omitted="provenance analysis")
        path = "/runs/" + snap["runId"]
        dto(snap["answer"], "core/AgentTypes.Answer", omitted="userOnlyText")
        eid = snap["answer"]["evidenceIds"][0]
        proof = await wire(http, "GET", path + "/evidence/" + eid)
        dto(proof, "core/AgentTypes.Evidence")
        dto(proof["owner"], "core/AgentTypes.AccessScope")
        dto(proof["data"], "core/AgentTypes.MetricData")
        assert proof["id"] == eid and proof["runId"] == snap["runId"]
        assert {k for k, v in proof.items() if v is not None} == {"id", "runId", "owner", "data"}
        stopped = await wire(http, "POST", path + "/cancel")
        assert stopped == snap
        stream = await wire(http, "GET", path + "/events", media="text/event-stream")
        assert stream.headers["x-accel-buffering"] == "no"
        events = []
        for block in stream.text.rstrip("\n").split("\n\n"):
            seq, name, payload = block.split("\n")
            event = json.loads(payload.removeprefix("data:"))
            dto(event, "core/AgentTypes.Event")
            assert seq == f"id:{event['sequence']}" and name == f"event:{event['type']}"
            events.append(event["type"])
        assert events[-1] == "DONE" and events.count("DONE") == 1
        await traces(wire, http, snap)
        session = "/sessions/" + snap["sessionId"]
        turns = await wire(http, "GET", session + "/messages")
        for turn in turns:
            dto(turn, "core/MemoryTypes.Message")
            assert turn["runId"] == snap["runId"]
        assert [it["role"] for it in turns] == ["USER", "ASSISTANT"]
        await wire(http, "DELETE", session, status=202, media=None)


async def traces(wire, http, snap):
    path = "/traces/" + snap["traceId"]
    spans = await wire(http, "GET", path)
    for index, span in enumerate(spans):
        dto(
            span,
            "harness/trace/TraceEnvelope.TraceEnvelope",
            extra="runId startedAt payload" if not index else "payload",
        )
    records = await wire(http, "GET", path + "/records")
    java = (JAVA / "harness/trace/TraceRecord.java").read_text("utf8")
    expected = set(re.findall(r'r\.put\("(\w+)"', java))
    for key in (
        "content",
        "prompt_text",
        "tool_input",
        "tool_output",
        "error",
        "code_snippet",
        "execution_result",
    ):
        expected.update((key, key + "_ref", key + "_state"))
    for record, span in zip(records, spans, strict=True):
        assert set(record) == expected
        assert set(record["token_usage"]) == {"input", "output", "total", "state"}
        assert record["span_id"] == span["spanId"] and record["trace_id"] == snap["traceId"]
        assert record["content"] is None and record["prompt_text"] is None
    root = spans[0]
    ref = root["payload"]
    url = "/runs/{runId}/trace-payloads/{spanId}/{direction}/{bytes}/{sha}".format(**root, **ref)
    response = await wire(http, "GET", url, raw=True)
    assert len(response.content) == ref["bytes"]
    assert hashlib.sha256(response.content).hexdigest() == ref["sha"]
    assert response.json()["kind"] == "METADATA_ONLY"


async def test_live_trace_adds_detail_only_after_child_finishes():
    async with client() as (http, svc):
        user = await svc.bridge.principal("demo")
        row, _ = await svc.ledger.admit(user, {"message": "指标"}, None)
        rid = row["snapshot"]["runId"]
        url = API + "/traces/" + row["snapshot"]["traceId"]
        await svc.ledger.transition(user.owner, rid, "QUEUED", "RUNNING")
        call = await svc.ledger.tool(user.owner, rid, "query_video_metrics", "start")
        root, pending = (await http.get(url)).json()
        dto(root, "harness/trace/TraceEnvelope.TraceEnvelope", extra="runId startedAt payload")
        dto(pending, "harness/trace/TraceEnvelope.TraceEnvelope")
        assert pending["status"] == "UNSET"
        await svc.ledger.tool(user.owner, rid, "query_video_metrics", "error", call)
        _, failed = (await http.get(url)).json()
        dto(failed, "harness/trace/TraceEnvelope.TraceEnvelope", extra="payload")
        assert failed["spanId"] == pending["spanId"] and failed["status"] == "ERROR"
        assert set(failed["payload"]) == {"direction", "bytes", "sha"}


async def feedback(wire, _):
    # Simulate a transient expiry *after* the export; the resumed run still
    # consumes the same frozen snapshot. No request leaves MockTransport.
    bridge = Bridge()
    bridge.expire = True
    async with client(LIVE, bridge) as (http, svc):
        snap = await wire.run(http, svc, "生成反馈报告")
        dto(snap["operation"], "core/PendingOperation.PendingOperation")
        path = "/runs/" + snap["runId"] + "/analysis"
        bridge.expire = False
        progress = await wire(http, "GET", path)
        assert set(progress) == set(
            "job_id phase completed_work model_calls charged_tokens deadline error_code".split()
        )
        assert progress["job_id"] == snap["runId"] and progress["phase"] == "WAITING_AUTH"
        assert await wire(http, "POST", path + "/resume") == {"status": "RESUMED", "job_id": snap["runId"]}
        if worker := svc.inflight.get(snap["runId"]):
            await worker
        assert (await wire(http, "GET", path))["phase"] == "READY"
        assert bridge.exports == 1

    async with client() as (http, svc):
        snap = await wire.run(http, svc, "结合视频画面生成观众反馈报告")
        path = "/runs/" + snap["runId"]
        [artifact] = await wire(http, "GET", path + "/artifacts")
        assert set(artifact) == {"artifactId", "mediaType", "sizeBytes", "sha256", "id", "name", "evidenceId"}
        assert artifact["artifactId"] == artifact["id"]
        download = await wire(http, "GET", path + "/artifacts/" + artifact["artifactId"], media="text/plain")
        assert len(download.content) == artifact["sizeBytes"]
        assert hashlib.sha256(download.content).hexdigest() == artifact["sha256"]
        report = path + "/reports/" + artifact["artifactId"]
        html = await wire(http, "GET", report, media="text/html")
        assert "default-src 'none'" in html.headers["content-security-policy"]
        assert html.content == download.content
        body = await wire(http, "GET", report + "/json")
        dto(body, "feedback/FeedbackReportJson.FeedbackReportJson", extra="demo")
        dto(body["topics"][0], "feedback/FeedbackReportJson.TopicView", extra="members")
        dto(body["playback"], "feedback/FeedbackPlaybackTrend.FeedbackPlaybackTrend")
        dto(body["keywords"][0], "feedback/FeedbackReportJson.Keyword")
        # Exact aggregation counts, compression provenance and reply context
        # are not supplied by the current Python representative renderer.
        dto(
            body["topics"][0]["representatives"][0],
            "feedback/FeedbackCompression.Representative",
            omitted="context exactMessages textProvenance contextProvenance replies",
        )
        dto(
            body["videoDetails"],
            "feedback/FeedbackReportJson.VideoDetails",
            extra="videoId sourceVersion summary coverage",
        )
        assert body["videoDetails"]["transcriptAvailable"] is True
        assert body["videoDetails"]["momentMatchMaxGapMs"] == 15000
        dto(body["videoDetails"]["moments"][0], "core/VideoContent.Moment")
        dto(body["originalSearchPool"][0], "feedback/FeedbackReportJson.Original", extra="id")


async def draft(wire, _):
    async with client() as (http, svc):
        snap = await wire.run(http, svc, "给视频1001拟2条评论草稿")
        path = "/runs/" + snap["runId"] + "/creator-draft"
        preview = await wire(http, "GET", path)
        dto(preview, "interaction/CreatorDraft.CreatorDraft")
        dto(preview["basis"], "interaction/CreatorDraft.Basis")
        assert preview["state"] == "DRAFT" and len(preview["items"]) == 2
        for item in preview["items"]:
            dto(item, "interaction/CreatorDraft.Item")
            assert item["playbackMs"] is None
        # Only the demo bridge implements an in-memory no-op confirmation.
        assert svc.bridge.base_url is None and not svc.settings.allow_publish
        result = await wire(http, "POST", path + "/confirm", json={"items": preview["items"]})
        assert result == {**preview, "state": "PUBLISHED"}


async def media(wire, monkeypatch):
    async with client() as (http, svc):
        v = video(svc)
        prefix = "/videos/1001"
        transcript = prefix + "/transcript"
        identity = await wire(http, "GET", transcript + "/identity")
        dto(identity, "video/content/ContentReadAuthority.Identity")
        dto(identity["asset"], "video/content/ContentAssetKey.ContentAssetKey")
        assert identity["asset"]["videoId"] == "1001"
        version = identity["asset"]["sourceVersion"]
        q = {**QUERY, "sourceVersion": version}
        bundle = await wire(http, "POST", transcript + "/query", json=q)
        dto(bundle, "video/content/TranscriptRetrievalService.Bundle")
        assert bundle["status"] == "PARTIAL"
        dto(bundle["requested"], "video/content/TranscriptRetrievalService.Range")
        excerpt = bundle["excerpts"][0]
        dto(excerpt, "video/content/TranscriptRetrievalService.Excerpt")
        reference = {"context": q, "citationId": excerpt["citationId"]}
        assert await wire(http, "POST", transcript + "/citation", json=reference) == excerpt
        index = prefix + "/index"
        assert await wire(http, "GET", index) == {"status": "NOT_INDEXED", "chunks": []}
        queued = await wire(http, "POST", index)
        dto(queued, "video/index/VideoIndex.VideoIndex")
        assert queued["videoId"] == 1001 and queued["errorCode"] is None
        if v.index_tasks:
            await asyncio.gather(*list(v.index_tasks.values()))
        ready = await wire(http, "GET", index)
        dto(ready, "video/index/VideoIndex.VideoIndex")
        assert ready["status"] == "READY" and ready["jobId"] == queued["jobId"]
        dto(ready["chunks"][0], "video/index/VideoIndex.Chunk")
        dto(await wire(http, "DELETE", index), "video/index/VideoIndex.VideoIndex")
        notes = prefix + "/notes"
        lookup = await wire(http, "GET", notes)
        dto(lookup, "api/VideoNotesController.StatusResponse")
        assert lookup["jobId"] is None

        async def reject_once(self, doc):
            async def invalid(_):
                return {"passed": False, "overview": ""}

            return await self.call("summary", None, invalid)

        async def drain():
            async with asyncio.timeout(10):
                while v.pending_notes:
                    await asyncio.sleep(0.01)

        with monkeypatch.context() as patch:
            patch.setattr(NotesWorker, "summarize", reject_once)
            created = await wire(
                http,
                "POST",
                notes,
                status=202,
                headers={"Idempotency-Key": "notes"},
                json={"sourceVersion": version},
            )
            dto(created, "api/VideoNotesController.StatusResponse")
            await drain()
        job = notes + "/" + created["jobId"]
        assert (await wire(http, "GET", job))["status"] == "PARTIAL"
        resumed = await wire(http, "POST", job + "/retry", status=202)
        dto(resumed, "api/VideoNotesController.StatusResponse")
        await drain()
        finished = await wire(http, "GET", job)
        dto(finished, "api/VideoNotesController.StatusResponse")
        assert finished["status"] == "READY"
        doc = await wire(http, "GET", job + "/document")
        dto(doc, "video/notes/NotesDocument.NotesDocument")
        dto(doc["coverage"], "video/notes/NotesCoverage.NotesCoverage")
        dto(doc["coverage"]["units"][0], "video/notes/NotesCoverage.Unit")
        section = doc["sections"][0]
        dto(section, "video/notes/NotesDocument.Section")
        dto(section["range"], "video/notes/NotesCoverage.Range")
        block = section["blocks"][0]
        dto(block, "video/notes/NotesDocument.Block")
        dto(block["citations"][0], "video/notes/NotesDocument.Citation")


async def memory(wire, _):
    async with client() as (http, svc):
        settings = "/memory-settings"
        conf = await wire(http, "GET", settings)
        dto(conf, "memory/PersonalMemory.Settings")
        changed = await wire(http, "PATCH", settings, json={"mode": "ON", "expectedVersion": conf["version"]})
        dto(changed, "memory/PersonalMemory.Settings")
        auto = await wire(
            http,
            "PUT",
            settings + "/automatic",
            json={"enabled": True, "expectedVersion": changed["version"]},
        )
        dto(auto, "memory/PersonalMemory.Settings")
        assert auto["autoExtract"] is True
        topic = await wire(http, "POST", "/memory-topics", json={"name": "测试"})
        assert set(topic) == {"id"}
        assert await wire(http, "GET", "/memory-topics") == [{**topic, "name": "测试"}]
        created = await wire(
            http,
            "POST",
            "/memories",
            headers={"Idempotency-Key": "create"},
            json={"expectedVersion": 0, "content": CONTENT},
        )
        dto(created, "memory/PersonalMemory.Receipt")
        path = "/memories/" + created["id"]
        edited = await wire(
            http,
            "PATCH",
            path,
            headers={"Idempotency-Key": "update"},
            json={"expectedVersion": created["version"], "content": {**CONTENT, "text": "请详细回答"}},
        )
        dto(edited, "memory/PersonalMemory.Receipt")
        page = await wire(http, "GET", "/memories")
        dto(page, "memory/PersonalMemory.Page")
        entry = await wire(http, "GET", path)
        dto(entry, "memory/PersonalMemory.Entry")
        dto(entry["content"], "memory/PersonalMemory.Content")
        dto(entry["content"]["scope"], "memory/PersonalMemory.Scope")
        assert page["items"] == [entry] and entry["content"]["expiresAt"] is None
        deleted = await wire(
            http,
            "DELETE",
            path,
            params={"expectedVersion": edited["version"]},
            headers={"Idempotency-Key": "delete"},
        )
        dto(deleted, "memory/PersonalMemory.Receipt")
        snap = await wire.run(http, svc, "请记住我的偏好：密码：不应保存")
        run = "/runs/" + snap["runId"]
        used = await wire(http, "GET", run + "/memory")
        assert set(used) == {"items", "jobs", "snapshotSequence"}
        [job] = await wire(http, "GET", run + "/memory-jobs")
        assert used["jobs"] == [job]
        assert job["state"] == "DEAD" and job["attempts"] == 1
        again = await wire(
            http,
            "POST",
            run + "/memory-jobs/" + job["job_id"] + "/retry",
            headers={"Idempotency-Key": "retry"},
        )
        assert again["attempts"] == 2 and again["job_id"] == job["job_id"]
        for item in (job, again):
            assert set(item) == set(
                "job_id run_id job_type state attempts model_calls model_version error_code trace_id "
                "created_at decision_counts id runId status epoch eraseEpoch errorCode".split()
            )
            assert item["run_id"] == item["runId"] == snap["runId"]
            assert item["model_calls"] == 0 and item["model_version"] is None
            assert item["error_code"] == item["errorCode"]
            assert item["trace_id"] == snap["traceId"] and item["created_at"]
        reset = await wire(http, "POST", "/memories/reset", headers={"Idempotency-Key": "reset"})
        dto(reset, "memory/PersonalMemory.Receipt")


SCENARIOS = [
    ("AssistantCapabilities CreatorAccess Models", discovery),
    ("Agent TraceQuery TraceDetail", runtime),
    ("FeedbackOperation Report Storage", feedback),
    ("CreatorDraft", draft),
    ("TranscriptQuery VideoIndex VideoNotes", media),
    ("PersonalMemory", memory),
]


@pytest.mark.parametrize(("controllers", "scenario"), SCENARIOS, ids=[fn.__name__ for _, fn in SCENARIOS])
async def test_success_contracts(controllers, scenario, monkeypatch):
    wire = Wire()
    await scenario(wire, monkeypatch)
    # StorageController covers both sessions (runtime) and files (feedback).
    expected = {key for key, name in ROUTES.items() if name in controllers.split()}
    sessions = {key for key in ROUTES if "/sessions/" in key}
    if scenario is runtime:
        expected |= sessions
    if scenario is feedback:
        expected -= sessions
    assert expected <= wire.seen
