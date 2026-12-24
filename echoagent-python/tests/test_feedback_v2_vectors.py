"""All network boundaries use in-memory HTTPX transports."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from echoagent.business import Business
from echoagent.contracts import AgentError, Principal
from echoagent.feedback import start_warmer
from echoagent.feedback.index import CACHE, checked, configured_index, encode, reference, version
from echoagent.feedback.snapshot import Unit, compact, counts
from echoagent.feedback.vectors import Provider
from echoagent.feedback.warm import Warmer
from echoagent.store import Store

TOKEN = "test-service-key-" * 2
LEASE = {"videoId": 1001, "ownerId": "43", "tenantId": "one", "token": "lease-token", "generation": 9}
P = Principal("one", "43", "private-user-token")


def make(i=1, **kwargs):
    base = dict(
        id=f"C:{i}",
        source="COMMENT",
        originalId=str(i),
        replyContext="",
        author=False,
        createdAt="2026-02-14T16:00:00Z",
        userId="55",
        text="请把字幕放大一些" + str(i),
    )
    return Unit.model_validate({**base, **kwargs})


@pytest.fixture
def config(monkeypatch):
    for key, value in {
        "EMBEDDING_URL": "https://vector.example/embeddings",
        "EMBEDDING_API_KEY": "vector-key",
        "EMBEDDING_MODEL": "text",
        "EMBEDDING_REVISION": "v1",
        "EMBEDDING_DIMENSIONS": "2",
        "VECTOR_STORE": "sql",
        "WARM_TOKEN": TOKEN,
    }.items():
        monkeypatch.setenv("ECHO_FEEDBACK_" + key, value)
    monkeypatch.delenv("ECHO_FEEDBACK_WARM_ENABLED", raising=False)


class Site:
    def __init__(self, rows=None):
        self.rows = rows if rows is not None else [make()]
        self.completions = []
        self.embedded = []
        self.lease = LEASE
        self.broken = False
        self.status = 200

    async def send(self, req):
        path = req.url.path
        body = json.loads(req.content)
        if path == "/embeddings":
            assert req.headers["authorization"] == "Bearer vector-key"
            assert "X-Vector-Work-Token" not in req.headers
            assert P.token.encode() not in req.content and b"userId" not in req.content
            self.embedded.append(body["input"])
            await asyncio.sleep(0.001)
            return httpx.Response(
                200,
                json={
                    "model": "text",
                    "data": [{"index": i, "embedding": [3, 4]} for i, _ in enumerate(body["input"])],
                },
            )
        assert req.headers["X-Vector-Work-Token"] == TOKEN and "Authorization" not in req.headers
        assert path.startswith("/internal/agent/vector-work/")
        if path.endswith("/claim"):
            return httpx.Response(200, json=self.lease) if self.lease else httpx.Response(204)
        if path.endswith("/snapshot"):
            assert body == self.lease
            receipt = {"counts": counts(self.rows).model_dump(), "dataAsOf": "2026-02-15T00:00:00Z"}
            records = [{"unit": row.model_dump(mode="json")} for row in self.rows]
            if not self.broken:
                records.append({"receipt": receipt})
            return httpx.Response(
                self.status,
                content=b"\n".join(map(compact, records)),
                headers={"Content-Type": "application/x-ndjson"},
            )
        assert path.endswith("/complete")
        self.completions.append(body)
        return httpx.Response(200)


@pytest.fixture
async def service(config, tmp_path):
    site = Site()
    async with httpx.AsyncClient(transport=httpx.MockTransport(site.send)) as client:
        svc = SimpleNamespace(
            client=client,
            bridge=Business("https://web.example", client),
            store=Store(f"sqlite+aiosqlite:///{tmp_path}/vectors.db"),
        )
        await svc.store.start()
        try:
            yield site, svc
        finally:
            await svc.store.close()


async def test_warm_claim_success_no_work_delete_and_immutable_generation(service):
    site, svc = service
    assert start_warmer(svc) is None
    worker = Warmer(svc)
    site.lease = None
    assert await worker.poll() is None and not site.completions
    site.lease = {**LEASE, "ownerId": None}
    assert await worker.poll() == {} and not site.embedded
    site.lease = LEASE
    site.rows.extend([make(2, author=True), make(3, reply=True), make(4, text="哈哈哈")])
    assert (await worker.poll())["vector_generated"] == 1
    assert (await worker.poll())["vector_prewarm_hits"] == 1
    assert site.completions[-1] == {"lease": LEASE, "success": True}
    assert site.embedded == [[make().text]]
    saved = await svc.store.scan(P.owner, CACHE)
    assert len(saved) == 1 and make().text not in str(saved) and TOKEN not in str(saved)
    await svc.store.close()
    svc.store = Store(str(svc.store.engine.url))
    await svc.store.start()
    assert (await worker.poll())["vector_prewarm_hits"] == 1 and len(site.embedded) == 1


@pytest.mark.parametrize("condition", ["denied", "truncated", "budget", "cancelled"])
async def test_failed_lease_never_acknowledges_success(service, condition):
    site, svc = service
    worker = Warmer(svc)
    if condition == "denied":
        site.status = 409
    if condition == "truncated":
        site.broken = True
    if condition == "budget":
        worker.max_calls = 1
        site.rows = [make(i) for i in range(1, 18)]
    if condition == "cancelled":

        async def interrupt(lease):
            raise asyncio.CancelledError()

        worker.process = interrupt
    with pytest.raises((AgentError, ValueError, asyncio.CancelledError)):
        await worker.poll()
    assert site.completions == [{"lease": LEASE, "success": False}]
    assert len(site.embedded) == int(condition == "budget")


async def test_overlapping_work_deduplicates_only_exact_versions(service, monkeypatch):
    site, svc = service

    async def analyze(p=P, video=1001, row=None):
        stats = {}

        async def checkpoint(charge):
            pass

        result = await encode(
            svc,
            Provider.configured("EMBEDDING"),
            configured_index(svc, p.owner),
            p,
            video,
            [row or make()],
            stats,
            checkpoint,
        )
        assert result == [[0.6, 0.8]]
        return stats

    results = await asyncio.gather(analyze(), analyze())
    assert sum(item["vector_report_hits"] for item in results) == 1
    await analyze(Principal("two", "43", "other"))
    await analyze(Principal("one", "44", "other"))
    await analyze(video=1002)
    await analyze(row=make(text="修改后的正文"))
    await analyze(row=make(2))
    await analyze(row=make(likeCount=100))
    monkeypatch.setenv("ECHO_FEEDBACK_EMBEDDING_REVISION", "v2")
    await analyze()
    assert len(site.embedded) == 7


async def test_milvus_strong_read_and_cross_scope_rejection(config, monkeypatch):
    for key, value in {
        "VECTOR_STORE": "milvus",
        "MILVUS_URL": "https://db.example",
        "MILVUS_COLLECTION": "feedback",
        "MILVUS_TOKEN": "db-token",
    }.items():
        monkeypatch.setenv("ECHO_FEEDBACK_" + key, value)
    ref = reference(P, 1001, make(), version(Provider.configured("EMBEDDING")))
    rows = []

    def send(req):
        assert req.headers["authorization"] == "Bearer db-token"
        body = json.loads(req.content)
        assert body["dbName"] == "default" and body["collectionName"] == "feedback"
        assert req.url.path.startswith("/v2/vectordb/entities/")
        if req.url.path.endswith("/upsert"):
            rows.extend(body["data"])
            return httpx.Response(200, json={"code": 0, "data": {"upsertCount": 1}})
        assert body["id"] == [ref["id"]] and body["consistencyLevel"] == "Strong"
        return httpx.Response(200, json={"code": 0, "data": rows})

    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
        index = configured_index(SimpleNamespace(client=client), P.owner)
        await index.put([{**ref, "vector": [3, 4], "origin": "PREWARM"}])
        assert checked(await index.get([ref]), [ref], 2)[ref["id"]] == ([0.6, 0.8], "UNKNOWN")
        for change in [
            {"scope_key": "wrong"},
            {"vector": [True, 0]},
            {"content_version": ""},
            {"vector": [0, 0]},
        ]:
            with pytest.raises(ValueError):
                checked([{**rows[0], **change}], [ref], 2)


async def test_warm_invalid_config_rejected_before_network(service, monkeypatch):
    site, svc = service
    monkeypatch.setenv("ECHO_FEEDBACK_WARM_ENABLED", "1")
    monkeypatch.setenv("ECHO_FEEDBACK_WARM_TOKEN", "short")
    with pytest.raises(ValueError):
        start_warmer(svc)
    assert site.completions == site.embedded == []


def test_discussion_requires_exact_root_and_caps_distinct_replies():
    from echoagent.feedback.materials import Materials, Proposal

    root = make(1)
    chain = json.dumps([{"id": "1", "text": root.text}])
    replies = [make(i, replyContext=chain, likeCount=i) for i in range(2, 10)]
    wrong = make(10, replyContext='[{"id":"1","text":"mismatch"}]')
    materials = Materials([root, *replies, wrong])
    items = materials.discussion(materials.projection()[1])
    assert [item["id"] for item in items] == ["C:1", "C:10"]
    assert [row["id"] for row in items[0]["replies"]] == [f"C:{i}" for i in range(9, 4, -1)]
    _, ids = materials.confirm(
        [Proposal(title="标题", observation="反馈", recommendation="", members=["C:1"])]
    )
    assert len(ids) == 6 and "C:10" not in ids
