"""Offline semantic recall checks. The embedding peer binds only an ephemeral loopback socket."""

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace

import pytest
from test_memory_v3 import add, fixture, run
from test_recall_v7 import item, submitted

from echoagent import memory_recall, memory_semantic
from echoagent.config import Settings

MODEL = "test-fixture-v1"
QUESTION = "周末去哪儿登山"
NEAR = "徒步时喜欢温和的坡度"
FAR = "烹饪时多放香草"
STYLE = "我喜欢用中文回答"


def options(port):
    return Settings(share_preferences=True, memory_embedding_port=port, memory_embedding_model=MODEL)


def reply(vectors, model=MODEL):
    rows = [{"index": i, "embedding": v} for i, v in enumerate(vectors)]
    return json.dumps({"model": model, "data": rows[::-1]}).encode()


@asynccontextmanager
async def peer(*, redirect=False, wait=False):
    """Serve known vectors over HTTP, independently of the mock chat provider."""
    inputs = []
    ready, proceed, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def handle(reader, writer):
        try:
            headers = (await reader.readuntil(b"\r\n\r\n")).decode().split("\r\n")
            fields = dict(s.lower().split(": ", 1) for s in headers if ": " in s)
            body = json.loads(await reader.readexactly(int(fields["content-length"])))
            inputs.append((headers[0], fields, body))
            ready.set()
            if wait:
                await proceed.wait()
            if redirect:
                response = b"307 Temporary Redirect\r\nLocation: /rejected"
                content = b""
            else:
                response = b"200 OK"
                known = {QUESTION: [4, 0, 0], NEAR: [8, 1, 0], FAR: [0, 10, 0]}
                content = reply([known.get(text, [0, 0, 1]) for text in body["input"]])
            writer.write(
                b"HTTP/1.1 "
                + response
                + b"\r\nConnection: close\r\nContent-Type: application/json\r\n"
                + b"Content-Length: "
                + str(len(content)).encode()
                + b"\r\n\r\n"
                + content
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
            closed.set()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    async with server:
        try:
            yield server.sockets[0].getsockname()[1], inputs, ready, proceed
        finally:
            proceed.set()
            if ready.is_set():
                await asyncio.wait_for(closed.wait(), 3)


async def test_loopback_only_user_text_and_authorized_semantic_reference(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    async with peer() as (port, sent, _, _), fixture() as (c, svc, requests, _, release):
        release.set()
        mid = await add(c, NEAR)
        await add(c, FAR)
        await add(c, STYLE)
        await add(c, "请采用我的页面偏好", "VIDEO", "1001")
        topic = (await c.post("memory-topics", json={"name": "登山"})).json()["id"]
        await add(c, "请采用我的主题偏好", "TOPIC", topic)
        await run(c, svc, QUESTION)
        assert not sent and submitted(requests[-1]) == [STYLE]
        svc.settings = svc.ledger.settings = replace(
            svc.settings, memory_embedding_port=port, memory_embedding_model=MODEL
        )
        path = await run(c, svc, QUESTION)
        [(method, headers, payload)] = sent
        assert method == "POST /v1/embeddings HTTP/1.1"
        assert not {"authorization", "cookie", "proxy-authorization"} & headers.keys()
        assert payload == {"model": MODEL, "input": [QUESTION, FAR, NEAR], "encoding_format": "float"}
        assert submitted(requests[-1]) == [STYLE, NEAR]
        detail = (await c.get(path + "/memory")).raise_for_status().json()
        assert [r["id"] for r in detail["items"]][1] == mid
        snap = (await c.get(path)).raise_for_status().json()
        assert snap["totalModelCalls"] == 1 and snap["status"] == "SUCCEEDED"
        row = await svc.store.get((await svc.bridge.principal("demo")).owner, "runs", snap["runId"])
        assert NEAR not in json.dumps(row, ensure_ascii=False) and "[8, 1, 0]" not in str(row)


async def test_consent_reset_during_embedding_stops_before_chat_dispatch():
    async with peer(wait=True) as (port, sent, ready, proceed), fixture() as (c, svc, requests, _, release):
        release.set()
        svc.settings = svc.ledger.settings = replace(
            svc.settings, memory_embedding_port=port, memory_embedding_model=MODEL
        )
        await add(c, NEAR)
        task = asyncio.create_task(run(c, svc, QUESTION))
        await asyncio.wait_for(ready.wait(), 5)
        (await c.post("memories/reset", headers={"Idempotency-Key": "forget"})).raise_for_status()
        proceed.set()
        snap = (await c.get(await task)).raise_for_status().json()
        assert snap["errorCode"] == "MEMORY_CONTEXT_CHANGED" and snap["answer"] is None
        assert len(sent) == 1 and not requests


async def test_redirect_is_not_followed_and_lexical_matches_survive():
    async with peer(redirect=True) as (port, sent, _, _):
        candidates = [item(NEAR), item(STYLE, 2)]
        result = await memory_recall.for_chat(QUESTION, None, [], candidates, options(port))
        assert result == [(2, candidates[1])] and len(sent) == 1


@pytest.mark.parametrize(
    "port,model",
    [
        (0, MODEL),
        (65536, MODEL),
        (True, MODEL),
        (None, MODEL),
        (8123, None),
        (8123, "https://remote.invalid/model"),
        (8123, "../../model"),
    ],
)
def test_reject_incomplete_or_invalid_local_settings(port, model):
    with pytest.raises(ValueError):
        Settings(memory_embedding_port=port, memory_embedding_model=model)


@pytest.mark.parametrize(
    "prompt",
    [
        "你好",
        "给我些灵感",
        "继续讲上次的事",
        "先不要使用记忆，给点建议",
        "请讲讲 #Python# 的用处",
        "邮箱 alice@example.invalid",
        "写一段视频旁白",
        "密码字符含义",
        "联系 139 0000 1111",
    ],
)
async def test_sensitive_light_and_referential_prompts_never_go_to_embedding(prompt, monkeypatch):
    async def forbidden(*_):
        pytest.fail("unexpected request")

    monkeypatch.setattr(memory_semantic, "_request", forbidden)
    await memory_recall.for_chat(prompt, None, [], [item(NEAR)], options(8011))


async def test_scope_kind_budget_and_consent_precede_embedding(monkeypatch):
    seen = []

    async def mock(port, raw):
        seen.append(json.loads(raw)["input"])
        return b"{}"

    monkeypatch.setattr(memory_semantic, "_request", mock)
    candidates = [item(NEAR), item(STYLE, 2)]
    await memory_recall.for_chat(
        QUESTION, None, [], candidates, replace(options(8011), share_preferences=False)
    )
    await memory_recall.for_chat(QUESTION, None, [], candidates, options(8011), contextual=True)
    await memory_recall.for_chat(QUESTION, "1001", [], candidates, options(8011))
    await memory_recall.for_chat(QUESTION, None, [], candidates, Settings(share_preferences=True))
    assert not seen
    private = [
        item("密 钥 不能用于召回", 21),
        item("我的电话是1234567", 22),
        item("未经允许的偏好", 23),
        item("来自视频页面", 24, "VIDEO", "1001"),
        item("非常长" * 90, 25),
    ]
    private[2]["content"]["kind"] = "PROFILE"
    ordinary = [item(f"口味偏好第{i}条", i) for i in range(1, 18)]
    await memory_recall.for_chat(QUESTION, None, [], ordinary + private, options(8011))
    assert seen == [[QUESTION, *[f"口味偏好第{i}条" for i in range(17, 5, -1)]]]


@pytest.mark.parametrize(
    "raw",
    [
        b"not-json",
        b'{"model":"test-fixture-v1","data":[],"data":[]}',
        reply([[1, 0], [3, 0], [0, 1]], model="other"),
        reply([[1, 0], [1, 0]]),
        reply([[1, 0], [0, 0], [0, 1]]),
        reply([[1, 0], [True, False], [0, 1]]),
        reply([[1, 0], [1, 0, 0], [0, 1]]),
        reply([[1, 0], [float("nan"), 0], [0, 1]]),
        reply([[1, 0], [1, 0], [0, 1]]).replace(b'"index": 2', b'"index": 1'),
        reply([[1, 0], [1, 1], [0, 1]]),
        reply([[1, 0], [1, 0], [1, 0.1]]),
    ],
)
async def test_invalid_mismatched_low_or_ambiguous_vectors_preserve_lexical_results(raw, monkeypatch):
    async def mock(*_):
        return raw

    monkeypatch.setattr(memory_semantic, "_request", mock)
    choices = [item(NEAR), item(FAR, 2), item(STYLE, 3)]
    result = await memory_recall.for_chat(QUESTION, None, [], choices, options(8011))
    assert result == [(2, choices[2])]


async def test_timeout_degrades_but_run_cancellation_propagates(monkeypatch):
    async def wait(*_):
        await asyncio.sleep(1)

    monkeypatch.setattr(memory_semantic, "_request", wait)
    monkeypatch.setattr(memory_semantic, "TIMEOUT", 0.01)
    choices = [item(NEAR), item(STYLE, 2)]
    result = await memory_recall.for_chat(QUESTION, None, [], choices, options(8011))
    assert result == [(2, choices[1])]

    async def cancelled(*_):
        raise asyncio.CancelledError

    monkeypatch.setattr(memory_semantic, "_request", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await memory_recall.for_chat(QUESTION, None, [], choices, options(8011))


@pytest.mark.parametrize("question", ["火车是怎么发明的", "相机的原理是什么？", "请问什么是徒步"])
async def test_factual_queries_keep_style_without_sharing_personal_interests(monkeypatch, question):
    async def unexpected(*args):
        pytest.fail("factual query should not be embedded")

    monkeypatch.setattr(memory_semantic, "_request", unexpected)
    choices = [item("旅行优先乘火车"), item("相机优先选轻便款", 2), item(NEAR, 3), item(STYLE, 4)]
    result = await memory_recall.for_chat(question, None, [], choices, options(8011))
    assert result == [(2, choices[-1])]


@pytest.mark.parametrize("value", ["0.49", "1.01", "nan", "-inf"])
def test_bad_embedding_cutoff(monkeypatch, value):
    monkeypatch.setenv("ECHO_MEMORY_EMBEDDING_MIN_COSINE", value)
    with pytest.raises(ValueError):
        Settings.env()


async def test_explicit_cutoff_still_requires_a_clear_lead(monkeypatch):
    raw = reply([[1, 0], [0.6, 0.8], [0, 1]])

    async def response(*args):
        return raw

    monkeypatch.setattr(memory_semantic, "_request", response)
    choices = [item(NEAR, 2), item(FAR, 1)]
    assert not await memory_recall.for_chat(QUESTION, None, [], choices, options(8011))
    lower = replace(options(8011), memory_embedding_min_cosine=0.59)
    assert await memory_recall.for_chat(QUESTION, None, [], choices, lower) == [(2, choices[0])]
    raw = reply([[1, 0], [0.6, 0.8], [0.61, 0.79]])
    assert not await memory_recall.for_chat(QUESTION, None, [], choices, lower)
