"""R12. Receipt-backed ranked reads, material tiers, representatives and bounded private reports."""

import base64
import hashlib
import json
import math
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from test_feedback_v2_vectors import make
from test_feedback_workflow import LIVE, Bridge, client, run

from echoagent import history
from echoagent.contracts import AgentError
from echoagent.feedback import workflow
from echoagent.feedback.materials import Materials
from echoagent.feedback.reading import RANKED, RankedComments, require_ranked
from echoagent.feedback.reports import HTML_BYTES, render
from echoagent.feedback.snapshot import Receipt, compact, counts
from echoagent.feedback.stores import JOBS
from echoagent.feedback.vectors import buckets, direct_focus, focus_recall, transform
from echoagent.ledger import fingerprint


def _rows():
    return [make(i, likeCount=n) for i, n in enumerate([None, 0, 9, 7, 9, None], 1)]


def test_ranked_offsets_cannot_jump_or_count_the_same_read_twice():
    reader = RankedComments(_rows(), 3)
    assert [row.id for row in reader.read(0, 1)] == ["C:3"]
    assert [row.id for row in reader.read(2, 1)] == ["C:4"]
    reader.read(0, 1)
    assert reader.contiguous == 1
    with pytest.raises(AgentError, match="INVALID_EVIDENCE"):
        reader.receipt()
    reader.read(1, 1)
    assert reader.receipt() == {"target": 3, "contiguous": 3, "ids": ["C:3", "C:5", "C:4"]}


@pytest.mark.parametrize("size", [0, 1, 6])
def test_ranked_short_snapshot_requires_end(size):
    reader = RankedComments(_rows()[:size], 10)
    if size:
        reader.read(1, 10)
        with pytest.raises(AgentError, match="INVALID_EVIDENCE"):
            reader.receipt()
        reader.read(0, 1)
    expected = {0: [], 1: ["C:1"], 6: ["C:3", "C:5", "C:4", "C:2", "C:1", "C:6"]}
    assert reader.receipt()["ids"] == expected[size]


@pytest.mark.parametrize("limit", [True, 0, -1, 11, 1.25])
def test_ranked_limit_bound(limit):
    with pytest.raises(AgentError, match="INVALID_ARGUMENTS"):
        RankedComments(_rows(), limit)


def test_ranked_does_not_mix_sources_or_duplicate_ids():
    bullet = make(id="D:1", source="DANMAKU")
    for rows in [[bullet, make()], [make(), make()]]:
        with pytest.raises(AgentError, match="INVALID_EVIDENCE"):
            RankedComments(rows, 3)


def _export(monkeypatch, rows):
    async def frozen(bridge, principal, request):
        assert {u.source for u in rows} <= set(request["sources"])
        return list(rows), Receipt(dataAsOf=datetime.now(UTC), counts=counts(rows))

    monkeypatch.setattr(workflow, "export", frozen)


async def _facts(http, snap):
    assert snap["status"] == "SUCCEEDED", snap.get("errorCode")
    rid, eid = snap["runId"], snap["answer"]["evidenceIds"][0]
    return (await http.get(f"/api/agent/runs/{rid}/evidence/{eid}")).json()["feedback"]


async def test_ranked_handoff_and_earlier_snapshot_page_are_ordered(monkeypatch):
    _export(monkeypatch, _rows())
    async with client() as (http, svc):
        snap = await run(http, svc, "前六条热评")
        facts = await _facts(http, snap)
        assert facts["protocol"] == RANKED
        principal = await svc.bridge.principal("demo")
        rid = snap["runId"]
        job = await svc.store.get(principal.owner, JOBS, rid)
        assert (
            job["ranked_read"]
            == facts["read_coverage"]
            == {"target": 6, "contiguous": 6, "ids": ["C:3", "C:5", "C:4", "C:2", "C:1", "C:6"]}
        )
        require_ranked(facts)
        for patch in [
            {"protocol": "not-ranked"},
            {"originals": [{**facts["originals"][0], "likes": True}, *facts["originals"][1:]]},
            {"read_coverage": {**job["ranked_read"], "contiguous": 1}},
            {"read_coverage": {**job["ranked_read"], "ids": ["C:3", "C:4"]}},
            {"originals": facts["originals"][:1]},
            {"next_offset": 4},
            {"complete": False},
            {"request": {**facts["request"], "sources": ["DANMAKU"]}},
        ]:
            with pytest.raises(AgentError, match="INVALID_EVIDENCE"):
                require_ranked({**facts, **patch})
        next_turn = await run(http, svc, "你好", sessionId=snap["sessionId"])
        task = SimpleNamespace(
            principal=principal,
            session_id=snap["sessionId"],
            run_id=next_turn["runId"],
            message="热评原文",
            context={"videoId": "1001"},
        )
        result = await history.read_result(
            svc, task, rid, job["evidence_id"], section="originals", offset=3, limit=2
        )
        assert [u["id"] for u in result["content"]["items"]] == ["C:2", "C:1"]
        assert result["content"]["next_offset"] == 5 and not result["content"]["complete"]


def _sized_text(size):
    text = "看字幕🎬"
    delta = size - Materials([make(7, text=text)]).projection()[0]
    return text + "画" * (delta // 3) + "a" * (delta % 3)


def _provider(monkeypatch):
    for key, value in {
        "EMBEDDING_URL": "https://embedding.example/embeddings",
        "EMBEDDING_API_KEY": "fake-vector",
        "EMBEDDING_MODEL": "model",
        "EMBEDDING_REVISION": "v2",
        "EMBEDDING_DIMENSIONS": "2",
        "ANALYSIS": "single",
    }.items():
        monkeypatch.setenv("ECHO_FEEDBACK_" + key, value)
    monkeypatch.delenv("ECHO_FEEDBACK_RERANK_URL", raising=False)
    bridge = Bridge()
    embedded = []

    def responder(request):
        if request.url.path == "/embeddings":
            texts = json.loads(request.content)["input"]
            embedded.extend(texts)
            data = [{"index": i, "embedding": [0.6, 0.8]} for i, _ in enumerate(texts)]
            return httpx.Response(200, json={"model": "model", "data": data})
        return bridge(request)

    return responder, embedded


@pytest.mark.parametrize("size", [32767, 32768, 32769])
async def test_utf8_direct_tier_reaches_exact_threshold_before_embedding(monkeypatch, size):
    root = make(7, text=_sized_text(size))
    reply = make(8, reply=True, replyContext=json.dumps([{"id": "7", "text": root.text}], ensure_ascii=False))
    estimate, payload = Materials([root, reply]).projection()
    assert estimate == size and bool(payload) == (size <= 32768)
    if payload:
        assert 4096 + len(compact(payload[0])) + 48 == size
        assert [item["id"] for item in payload] == ["C:7"]
    _export(monkeypatch, [root, reply])
    responder, embedded = _provider(monkeypatch)
    async with client(LIVE, responder) as (http, svc):
        facts = await _facts(http, await run(http, svc))
        assert facts["method"]["analysis_mode"] == ("DIRECT_LLM" if size <= 32768 else "REPRESENTATIVE_LLM")
        assert len(embedded) == int(size > 32768)
        rep = facts["topics"][0]["representatives"][0]
        assert rep["replies"][0]["id"] == "C:8"
        assert rep["textProvenance"]["snapshotHash"] == facts["snapshotHash"]


def test_mean_centering_separates_near_collinear_semantics_without_rewriting_cache():
    rows = [[0.99, -0.10], [0.99, 0.10]] * 10
    before = deepcopy(rows)
    transformed, reason = transform(rows)
    assert reason == "NONE" and rows == before
    assert all(math.isclose(math.hypot(*v), 1) for v in transformed)
    assert len(buckets(rows)) == 1
    assert buckets(transformed, threshold=0.30) == [list(range(0, 20, 2)), list(range(1, 20, 2))]
    near, reason = transform([*rows, [0.99, 0.0]])
    assert reason == "NONE" and near[-1] is None
    assert sum(map(len, buckets(near))) == 20


@pytest.mark.parametrize(
    ("vectors", "reason"),
    [
        ([[1, 0]] * 19, "TOO_FEW_EXPRESSIONS"),
        ([[1, 0], [1, 0.001]] * 10, "LOW_VARIANCE"),
        ([[1, 0]] * 6 + [[1, 0.1], [1, -0.1]] * 7, "TOO_MANY_NEAR_MEAN"),
    ],
)
def test_centering_raw_fallbacks(vectors, reason):
    actual, fallback = transform(vectors)
    assert actual is vectors and fallback == reason


def test_focus_recall_is_capped_deduplicated_and_matches_parent_text():
    rows = [make(i, text=f"字幕字号建议{i}", likeCount=i) for i in range(1, 28)]
    rows.extend(
        [
            make(28, text="我也这么想", replyContext='[{"id":"98","text":"字幕字号"}]', likeCount=100),
            make(29, text="建议字幕字号", likeCount=101, author=True),
            make(30, text="截然无关的内容", likeCount=102),
        ]
    )
    materials = Materials(rows)
    result = focus_recall(materials, "字幕字号", {"C:27"})
    assert [u.id for u in result] == ["C:28", *(f"C:{i}" for i in range(26, 13, -1))]
    assert focus_recall(materials, "分析", set()) == []


async def test_unscreened_focus_reaches_model_without_extra_embedding(monkeypatch):
    rows = [make(i, text=f"讲解速度{i}" + ("词" * 800), likeCount=1000 - i) for i in range(1, 20)]
    rows.append(make(20, text="字幕看不清", likeCount=0))
    # The fixture model only cites C:7. Choose that row as the most recent seed.
    rows[6] = rows[6].model_copy(update={"createdAt": datetime.now(UTC)})
    _export(monkeypatch, rows)
    responder, embedded = _provider(monkeypatch)
    monkeypatch.setenv("ECHO_FEEDBACK_SCREEN_LIMIT", "1")
    async with client(LIVE, responder) as (http, svc):
        snap = await run(http, svc, "生成反馈报告，聚焦字幕")
        facts = await _facts(http, snap)
        assert len(embedded) == 1 and "字幕" not in embedded[0]
        assert facts["method"]["selection"]["focus_recalled"] == 1
        owner = (await svc.bridge.principal("demo")).owner
        job = await svc.store.get(owner, JOBS, snap["runId"])
        assert job["selected"] == ["C:7", "C:20"]


def test_focused_reply_survives_the_like_cap_and_is_counted_only_once():
    rows = [make(1, text="画面建议")]
    for i in range(2, 10):
        rows.append(
            make(
                i,
                text=f"第{i}条" + ("声音问题" if i == 2 else "其他意见"),
                likeCount=i,
                replyContext='[{"id":"1","text":"画面建议"}]',
            )
        )
    materials = Materials(rows)
    extra = direct_focus(materials, "声音问题")
    assert [u["id"] for u in extra] == ["C:2"]
    payload = materials.discussion([*materials.projection()[1], *extra], independent={"C:2"})
    assert [item["id"] for item in payload] == ["C:1", "C:2"]
    assert [item["id"] for item in payload[0]["replies"]] == [f"C:{i}" for i in range(9, 4, -1)]


def test_only_declared_context_fields_can_enter_a_representative():
    unit = make(2, replyContext='[{"id":"1","text":"画面建议","userId":"87"}]')
    material = Materials([unit])
    rep = material.representative(unit)
    assert not rep["context"] and rep["contextProvenance"] is None
    assert b"userId" not in compact(material.projection()[1])
    with pytest.raises(ValueError):
        make(2, replyContext='[{"id":"1","text":"旧值","text":"新值"}]')


def test_replies_are_verified_like_sorted_deduplicated_and_limited():
    root = make(text="请把字幕放大", likeCount=900)

    def child(i, text, likes):
        return make(i, text=text, replyContext='[{"id":"1","text":"请把字幕放大"}]', likeCount=likes)

    rows = [root, *(child(i, f"这个建议不错{i}", i) for i in range(2, 10)), child(10, "这个建议不错9", 99)]
    rows.extend(
        [
            make(11, replyContext='[{"id":"1","text":"错误引用"}]', likeCount=500),
            make(12, replyContext='[{"id":"1","parentUnavailable":true}]', likeCount=500),
            child(13, "作者的回复", 400).model_copy(update={"author": True}),
            child(14, "未知赞数回复", None),
        ]
    )
    material = Materials(rows, snapshot_hash="a" * 64)
    _, items = material.projection()
    assert [u["id"] for u in items] == ["C:1", "C:11", "C:12"]
    group = material.discussion(items)[0]
    assert [u["id"] for u in group["replies"]] == ["C:10", "C:8", "C:7", "C:6", "C:5"]
    assert all(u["parentId"] == "C:1" for u in group["replies"])
    topic = material.confirm(material.rule_topics())[0][0]
    rep = topic["representatives"][0]
    assert rep["replies"] == group["replies"] and rep["exactMessages"] == 1
    assert rep["context"] == "" and rep["contextProvenance"] is None
    assert len(topic["members"]) == len(set(topic["members"]))


def test_provenance_is_sha256_of_original_not_normalized_or_elided_text():
    text = "看清字幕🎞" + "片段" * 160
    context = json.dumps([{"id": "9", "text": "标题🎞" * 300}], ensure_ascii=False)
    first = make(1, text=text, replyContext=context)
    material = Materials([first, make(2, text=" " + text, replyContext=context)], snapshot_hash="1" * 64)
    rep = material.representative(first)
    assert rep["exactMessages"] == 2
    for field, body, key, limit in [
        ("clean_text", text, "text", 300),
        ("replyContext", context, "context", 600),
    ]:
        assert rep[key] == body[:limit]
        assert rep[key + "Provenance"] == {
            "field": field,
            "memberId": "C:1",
            "valueHash": hashlib.sha256(body.encode()).hexdigest(),
            "snapshotHash": "1" * 64,
            "startCodePoint": 0,
            "endCodePoint": limit,
            "originalCodePoints": len(body),
        }


async def test_html_downgrades_images_before_originals_and_preserves_the_report():
    async with client() as (http, svc):
        facts = await _facts(http, await run(http, svc))
        report = (await http.get(facts["jsonUrl"])).json()
    frame = {
        "atMs": 900,
        "jpegBase64": base64.b64encode(b"\xff\xd8\xff" + b"0" * 17500 + b"\xff\xd9").decode(),
    }
    report["topics"][0].update(picture=frame, pictureCaption="<图片>")
    assert "<img " in render(report) and "&lt;图片&gt;" in render(report)
    report["originalSearchPool"] = [{"id": f"C:{i}", "text": "原文" * 400} for i in range(100)]
    before = deepcopy(report)
    html = render(report)
    assert len(html.encode()) <= HTML_BYTES
    assert "已省略配图" in html and "<img " not in html
    assert "全部 100 条" in html and "抽样摘录" not in html
    assert report == before
    report["summary"] = "字" * HTML_BYTES
    with pytest.raises(AgentError, match="ARTIFACT_TOO_LARGE"):
        render(report)


@pytest.mark.parametrize(("count", "sampled"), [(500, 500), (1500, 512)])
async def test_large_html_samples_but_authenticated_json_restores_every_frozen_chunk(
    monkeypatch, count, sampled
):
    rows = [make(i, text=f"字幕<script>{i}</script>" + "欢迎" * 200) for i in range(1, count + 1)]
    _export(monkeypatch, rows)
    async with client() as (http, svc):
        snap = await run(http, svc)
        facts = await _facts(http, snap)
        page = await http.get(facts["url"])
        assert page.status_code == 200 and len(page.content) <= HTML_BYTES
        assert f"抽样摘录 {sampled}/{count} 条" in page.text
        assert "C:1 · " in page.text and f"C:{count} · " in page.text
        assert "<script>" not in page.text and "&lt;script&gt;" in page.text
        owner = (await svc.bridge.principal("demo")).owner
        rid = snap["runId"]
        job = await svc.store.get(owner, JOBS, rid)
        assert len(job["manifest"]["partitions"]["COMMENT"]) > 1
        assert job["report"]["originalSearchPool"] == []
        assert facts["snapshotHash"] == fingerprint(job["manifest"])
        url = facts["jsonUrl"]
        assert (await http.get(url, headers={"Authorization": "Bearer other"})).status_code == 404
        response = await http.get(url)
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        pool = response.json()["originalSearchPool"]
        assert [(u["id"], u["text"]) for u in pool] == [(u.id, u.text) for u in rows]
        assert not (await svc.store.get(owner, JOBS, rid))["report"]["originalSearchPool"]
        # Reordering two otherwise intact chunks preserves counts but must fail the sealed receipt.
        job["manifest"]["partitions"]["COMMENT"].reverse()
        await svc.store.put(owner, JOBS, rid, job)
        assert (await http.get(url)).json()["code"] == "STORAGE_CORRUPT"
