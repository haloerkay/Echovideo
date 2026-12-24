"""A digest must always be cheaper than its originals, scoped and dispensable."""

import json
from contextlib import asynccontextmanager
from dataclasses import replace

import httpx
import pytest

from echoagent import chat_digest, chat_window
from echoagent.config import Settings
from echoagent.service import Service
from echoagent.telemetry import render


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "0")
    return Settings(
        database="sqlite+aiosqlite:///" + (tmp_path / "digest.db").as_posix(),
        model_url="https://offline.invalid",
        model_name="test",
        model_token="test",
        chat_summaries=True,
    )


@asynccontextmanager
async def chat(config):
    calls = []

    async def provider(request):
        calls.append(json.loads(request.content)["messages"])
        text = f"第{len(calls)}个片段。" + "风从山顶吹过。" * 25
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": text}}]})

    svc = Service(config, httpx.MockTransport(provider))
    await svc.start()
    person = await svc.bridge.principal("demo")

    async def send(message, sid=None):
        body = {"message": message}
        if sid:
            body["sessionId"] = sid
        rid = (await svc.create(person, body, None))["runId"]
        await svc.inflight[rid]
        return await svc.record(person, rid)

    try:
        yield svc, person.owner, send, calls
    finally:
        await svc.close()


async def story(send, count=9):
    sid = None
    for index in range(count):
        question = "小柒在塔下捡到红围巾，讲个故事" if not index else "继续写"
        if index == 6:
            question = "继续写，更正：围巾其实是紫色的"
        row = await send(question, sid)
        sid = row["snapshot"]["sessionId"]
        assert row["snapshot"]["status"] == "SUCCEEDED", (index, row["snapshot"]["errorCode"])
    return sid, row


async def test_long_chain_preserves_opening_and_correction_but_not_as_a_literal(config):
    async with chat(config) as (svc, owner, send, calls):
        sid, row = await story(send, 30)
        assert row["meta"]["chatMode"] == "DIGEST_REUSED"
        data = calls[-1][1]["content"]
        history = json.loads(data[data.index("[") :])
        digest = history[0]
        assert digest["fromTurn"] == 1 and digest["throughTurn"] == 25 and digest["omittedTurns"] > 0
        assert digest["omittedTurns"] + len(digest["summary"]) == 25
        assert "小柒" in str(digest) and "紫色" in str(digest)
        assert chat_window.size([digest]) <= 1800 and chat_window.size(history) <= 6000
        assert len(await svc.store.scan(owner, "chat_digest")) == 1
        spans, _ = render(row)
        assert "小柒" not in str(spans) and "紫色" not in str(spans)
        blocked = await send("请逐字复述第1轮的回答", sid)
        assert blocked["snapshot"]["status"] == "NEEDS_INPUT" and len(calls) == 30


async def test_restart_reuses_checked_digest_then_rolls_it_forward(config):
    async with chat(config) as (svc, owner, send, _):
        sid, row = await story(send)
        assert row["meta"]["chatMode"] == "DIGEST"
        saved = await svc.store.get(owner, "chat_digest", sid)
        assert chat_window.size(saved["lines"]) <= chat_digest.PREFIX_BYTES
    async with chat(config) as (svc, owner, send, calls):
        again = await send("回顾前面的故事", sid)
        assert again["meta"]["chatMode"] == "DIGEST_REUSED"
        assert len(calls) == 1 and "小柒" in str(calls[0])
        assert await svc.store.get(owner, "chat_digest", sid) == saved
        for _ in range(3):
            updated = await send("继续写", sid)
        assert updated["meta"]["chatMode"] == "DIGEST"
        assert await svc.store.get(owner, "chat_digest", sid) != saved
        await svc.ledger.delete_session(owner, sid)
        assert not await svc.store.scan(owner, "chat_digest")


@pytest.mark.parametrize("case", ["corrupt", "missing", "private", "topic", "disabled"])
async def test_cache_never_bypasses_originals_or_current_policy(case, config):
    async with chat(config) as (svc, owner, send, _):
        sid, _ = await story(send)
        if case == "corrupt":
            doc = await svc.store.get(owner, "chat_digest", sid)
            doc["lines"][0][1] = "被替换的摘要"
            await svc.store.put(owner, "chat_digest", sid, doc)
        if case in ("missing", "private"):
            rid = (await svc.store.get(owner, "sessions", sid))["runs"][2]
            if case == "missing":
                await svc.store.delete(owner, "runs", rid)
            else:
                row = await svc.store.get(owner, "runs", rid)
                row["meta"]["videoId"] = "1001"
                await svc.store.put(owner, "runs", rid, row)
    async with chat(replace(config, chat_summaries=case != "disabled")) as (_, _, send, calls):
        if case == "topic":
            await send("换个话题，聊聊绘画", sid)
        row = await send("继续写", sid)
        assert row["snapshot"]["status"] == "SUCCEEDED"
        assert "被替换的摘要" not in str(calls)
        assert ("小柒" in str(calls)) == (case == "corrupt")
        assert row["meta"].get("chatMode") != "DIGEST_REUSED"


def test_new_switches_are_explicit_and_default_off(monkeypatch):
    for key in ("ECHO_CHAT_SUMMARIES", "ECHO_MEMORY_BACKGROUND"):
        monkeypatch.delenv(key, raising=False)
    assert not Settings.env().chat_summaries and not Settings.env().background_memory
    monkeypatch.setenv("ECHO_CHAT_SUMMARIES", "1")
    monkeypatch.setenv("ECHO_MEMORY_BACKGROUND", "1")
    assert Settings.env().chat_summaries and Settings.env().background_memory


@pytest.mark.parametrize("n", [5, 6, 7])
def test_story_opening_does_not_drop_before_summary_threshold(n):
    turns = [
        chat_window.Turn(1, "first", "写一段故事，让一只海鸥去寻找大船。", "海鸥在沙滩上出发，迎风飞向大海。")
    ]
    turns.extend(chat_window.Turn(k, str(k), "继续写", "浪花拍打岩石。") for k in range(2, n + 1))
    projected = chat_window.project(turns)
    assert projected.mode == "STORY"
    assert "大船" in projected.records[0]["storyOpening"]
    assert projected.records[1:] == [t.pair() for t in turns[-4:]]
    assert chat_window.size(projected.records) <= 6000
