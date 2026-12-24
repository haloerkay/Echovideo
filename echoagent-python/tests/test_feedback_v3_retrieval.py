"""Third-round black-box and store checks; all HTTP boundaries are mocked."""

import base64
import json
from io import BytesIO

import httpx
import pytest
from PIL import Image
from test_feedback_v2_vectors import P, make
from test_feedback_v2_vectors import config as config
from test_feedback_v2_vectors import service as service
from test_feedback_workflow import LIVE, Bridge, client, run

from echoagent.contracts import AgentError
from echoagent.feedback.index import (
    CACHE,
    Milvus,
    SQLIndex,
    checked_neighbors,
    configured_index,
    reference,
    version,
)
from echoagent.feedback.pictures import attach_pictures, picture_html
from echoagent.feedback.reading import search_feedback
from echoagent.feedback.vectors import Provider, neighbors
from echoagent.feedback.warm import Warmer
from echoagent.feedback.workflow import _search


def bullet(i, at):
    return make(i, id=f"D:{i}", source="DANMAKU", playbackMs=at)


async def noop(charge):
    assert not charge


async def test_verified_inventory_retires_only_obsolete_scoped_versions(service, monkeypatch):
    monkeypatch.setenv("ECHO_FEEDBACK_VECTOR_PRUNE", "1")
    site, svc = service
    worker = Warmer(svc)
    site.rows = [make(), make(2), bullet(1, 100)]
    assert (await worker.poll())["vector_retired"] == 0
    index = configured_index(svc, P.owner)
    rev = version(worker.provider)
    foreign = reference(P, 1002, make(), rev)
    await index.put([{**foreign, "vector": [0, 1]}])
    site.rows = [make(text="观众修改的长评论"), bullet(1, 100)]
    site.broken = True
    with pytest.raises(AgentError):
        await worker.poll()
    assert len(await svc.store.scan(P.owner, CACHE)) == 4
    site.broken = False
    assert (await worker.poll())["vector_retired"] == 2
    assert (await worker.poll())["vector_retired"] == 0
    assert set(await svc.store.scan(P.owner, CACHE)) == {
        foreign["id"],
        *(reference(P, 1001, u, rev)["id"] for u in site.rows),
    }


async def test_sql_neighbors_preserve_reply_and_time_scope(service):
    _, svc = service
    index = configured_index(svc, P.owner)
    stats = {"neighbor_calls": 0, "neighbor_outside_snapshot": 0}
    units = [
        make(),
        make(2),
        make(3, replyContext='[{"id":"1","text":"example"}]'),
        bullet(1, 0),
        bullet(2, 15000),
        bullet(3, 15001),
        bullet(4, None),
    ]
    result = await neighbors(
        index, Provider.configured("EMBEDDING"), P, 1001, units, [[0, 1]] * len(units), noop, stats
    )
    assert result == [[0, 1], [2], [3, 4], [5], [6]]


async def test_milvus_search_rescores_and_intersects_and_deletes_exact_ids(config):
    provider = Provider.configured("EMBEDDING")
    refs = [
        reference(P, 1001, u, version(provider)) for u in (make(), make(2), make(3), make(2, text="过期内容"))
    ]
    scope = refs[0]["scope_key"]

    def send(request):
        body = json.loads(request.content)
        assert request.headers["authorization"] == "Bearer dbtoken"
        if request.url.path.endswith("/delete"):
            assert body["filter"] == f'scope_key == "{scope}" and id in ["{refs[3]["id"]}"]'
            return httpx.Response(200, json={"code": 0, "data": {}})
        assert request.url.path.endswith("/search") and body["filter"] == f'scope_key == "{scope}"'
        assert body["limit"] == 32 and body["consistencyLevel"] == "Strong"
        assert body["searchParams"]["metricType"] == "COSINE" and body["annsField"] == "vector"
        return httpx.Response(200, json={"code": 0, "data": [{**ref, "distance": 1} for ref in refs]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as http:
        index = Milvus(http, "https://db.example", "default", "collection", "dbtoken")
        stats = {"neighbor_calls": 0, "neighbor_outside_snapshot": 0}
        groups = await neighbors(
            index, provider, P, 1001, [make(), make(2), make(3)], [[1, 0], [1, 0], [0, 1]], noop, stats
        )
        assert groups == [[0, 1], [2]] and stats["neighbor_outside_snapshot"] == 2
        await index.delete(scope, "C", [refs[3]])
        with pytest.raises(ValueError):
            await index.delete(scope, "D", [refs[3]])
        hit = {**refs[1], "distance": 1}
        for change in (
            {"scope_key": "x"},
            {"distance": True},
            {"distance": float("nan")},
            {"id": "forged"},
            {"distance": 2},
        ):
            with pytest.raises(ValueError):
                checked_neighbors([{**hit, **change}], refs[0], 32)
        with pytest.raises(ValueError):
            checked_neighbors([hit, hit], refs[0], 32)


async def test_force_refresh_and_neighbor_degradation(config, monkeypatch):
    monkeypatch.setenv("ECHO_FEEDBACK_NEIGHBORS", "1")
    monkeypatch.setenv("ECHO_FEEDBACK_REUSE", "1")
    bridge = Bridge(text="字幕" * 6000)
    embedded = []
    static = None

    def respond(req):
        nonlocal static
        if req.url.path.endswith("/embeddings"):
            embedded.append(1)
            return httpx.Response(200, json={"model": "text", "data": [{"index": 0, "embedding": [1, 0]}]})
        if req.url.path.endswith("/feedback-snapshot"):
            response = bridge(req)
            if static is None:
                static = response.content
            return httpx.Response(200, content=static, headers={"content-type": "application/x-ndjson"})
        return bridge(req)

    async with client(LIVE, respond) as (http, svc):

        async def analyze(message="生成反馈报告"):
            snap = await run(http, svc, message)
            assert snap["status"] == "SUCCEEDED", snap
            job = await svc.store.get(P.owner, "feedback_jobs", snap["runId"])
            return job["selection"]

        assert (await analyze())["neighbor_calls"] == 1
        assert (await analyze())["vector_cache_hits"] == 1
        assert (await analyze("强制刷新并生成反馈报告"))["forced_refresh"]
        assert len(embedded) == bridge.calls == 2

        async def broken(*args):
            raise ValueError("invalid nearest neighbor response")

        monkeypatch.setattr(SQLIndex, "search", broken)
        assert (await analyze())["neighbor_degraded"]
        assert bridge.calls == 3 and len(embedded) == 2

        async def revoked(*args):
            raise AgentError("FORBIDDEN", 403)

        monkeypatch.setattr(SQLIndex, "search", revoked)
        snap = await run(http, svc)
        assert snap["status"] == "FAILED" and bridge.calls == 3


def test_search_literals_likes_and_parent_must_be_in_snapshot():
    rows = [
        make(2, likeCount=7, text="hello C++"),
        make(10, text="a" * 400 + "C++", likeCount=7),
        make(3, text="C++", replyContext='[{"id":"2","text":"obsolete"}]', likeCount=5),
        make(4, text="C++"),
        bullet(5, 10),
    ]
    result = search_feedback(rows, " c++ ", top_liked=3, limit=1)
    assert result["matches"][0]["id"] == "C:10" and "C++" in result["matches"][0]["match_excerpt"]
    assert result["matched_records"] == 3 and result["next_offset"] == 1
    result = search_feedback(rows, "不存在", exact_likes=5)
    assert result["exact_likes_fallback"] and result["direct_text_matches"] == 0
    assert result["matches"][0]["parent_text"] == "hello C++"
    assert "parent_text" not in search_feedback(rows[2:], "C++", exact_likes=5)["matches"][0]
    assert not search_feedback(rows, "不存在", exact_likes=7)["matches"]
    with pytest.raises(AgentError):
        search_feedback(rows, "C++", exact_likes=0, top_liked=2)
    with pytest.raises(AgentError, match="RESULT_NOT_FOUND"):
        _search({}, rows, "T1 C:3 原文", True, {"topics": [{"id": "T1", "members": ["C:2"]}]})


async def test_picture_binding_and_html(monkeypatch):
    from echoagent import video

    jpeg = BytesIO()
    Image.new("RGB", (2, 2)).save(jpeg, "JPEG")

    def frame(at):
        return {"atMs": at, "jpegBase64": base64.b64encode(jpeg.getvalue()).decode()}

    async def fake(svc, p, facts, positions):
        assert positions == [6000] and p == P
        return {"thumbnails": [frame(10), frame(5000)], "exactFrames": {"6000": frame(6000)}}

    monkeypatch.setattr(video, "report_pictures", fake)
    report = {
        "videoDetails": {"startMs": 0, "endMs": 7000, "sampledAtMs": [10]},
        "topics": [
            {
                "id": "T1",
                "selectedFrameMs": [],
                "representatives": [{"source": "DANMAKU", "playbackMs": 6000}],
            }
        ],
        "playback": {"counts": [2, 1], "bucketMs": 1000},
    }
    await attach_pictures(None, P, report)
    assert report["videoDetails"]["peakFrames"] == [frame(10)]
    assert report["topics"][0]["picture"] == frame(6000)
    assert "data:image/jpeg;base64," in picture_html(frame(10), "文字")
    assert not picture_html({"atMs": 10, "jpegBase64": '"><script>'}, "")
