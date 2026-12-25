"""Real ledger, graph and SQLite. Only the OpenAI-compatible transport is scripted."""

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace

import httpx
import pytest
from test_chat_digest_v7 import config as config
from test_checkpoints_v6 import interrupt, settled

from echoagent import chat_digest, chat_window, dialogue, generative_digest, memory
from echoagent.config import Settings
from echoagent.ledger import policy
from echoagent.model import usage
from echoagent.service import Service
from echoagent.telemetry import render

PROMPTS = {
    1: "小禾在塔下找到蓝色围巾。写个故事",
    2: "继续写。决定去山顶",
    3: "继续写。钥匙在哪里？",
    4: "继续写。更正，围巾是紫色的",
}


def item(seq, subject, text):
    return dict(source_turn=seq, role="user", subject=subject, text=text)


def response():
    return {
        "facts": [item(1, "围巾", "小禾在塔下找到蓝色围巾"), item(4, "围巾", "更正，围巾是紫色的")],
        "decisions": [item(2, "山顶", "决定去山顶")],
        "open_items": [item(3, "钥匙", "钥匙在哪里？")],
    }


@asynccontextmanager
async def engine(config, hook=None, *, generative_digest=True, **options):
    side, main = [], []

    async def provider(request):
        payload = json.loads(request.content)
        if "response_format" in payload:
            side.append(payload)
            message = {"role": "assistant", "content": json.dumps(response(), ensure_ascii=False)}
            if hook:
                await hook(message)
        else:
            main.append(payload["messages"])
            message = {"role": "assistant", "content": "风从山顶吹过，树影婆娑。" * 15}
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": message}],
                "usage": {"total_tokens": 57},
            },
        )

    svc = Service(
        replace(config, generative_digest=generative_digest, **options), httpx.MockTransport(provider)
    )
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")

        async def send(sid=None, text="继续写", **kwargs):
            body = dict(message=text, **kwargs)
            if sid:
                body["sessionId"] = sid
            rid = (await svc.create(p, body, None))["runId"]
            return await settled(svc, p, rid)

        yield svc, p, send, side, main
    finally:
        await svc.close()


async def start(send, n=8):
    sid = None
    for i in range(1, n + 1):
        row = await send(sid, PROMPTS.get(i, "继续写"))
        assert row["snapshot"]["status"] == "SUCCEEDED", (i, row["snapshot"]["errorCode"])
        sid = row["snapshot"]["sessionId"]
    return sid


def history(messages):
    content = messages[1]["content"]
    return json.loads(content[content.index("[") :])


async def test_sixty_five_turns_latest_correction_and_open_question(config):
    async with engine(config, model_stream=True) as (svc, p, send, side, main):
        sid = await start(send, 64)
        row = await send(sid, "回顾前面的故事")
        assert row["snapshot"]["turnSeq"] == 65
        assert row["meta"]["chatMode"] == "GENERATIVE"
        assert len(main) == 65 and len(side) == 15
        assert all(len(history(messages)) == 5 for messages in main[8:])
        assert row["snapshot"]["totalModelCalls"] == 2 and row["snapshot"]["preparationCalls"] == 0
        assert row["usage"] == 114 and row["observations"][0]["digest"] is True
        for payload in side:
            assert not payload["stream"] and "tools" not in payload
            assert payload["response_format"]["json_schema"]["strict"]
            raw = payload["messages"][1]["content"]
            assert len(raw.encode()) <= 6000 and sid not in raw and p.owner not in raw
            assert "digest" not in raw and "runId" not in raw
        records = history(main[-1])
        assert chat_window.size(records) == row["meta"]["chatBytes"] <= 6000
        assert chat_window.size(records[:1]) <= 1800
        assert records[0]["throughTurn"] == 60 and len(records) == 5
        digest = records[0]["digest"]
        assert digest["facts"] == response()["facts"][1:]
        assert digest["open_items"] == response()["open_items"]
        assert digest["decisions"] == response()["decisions"]
        assert "蓝色" not in str(records)
        assert "围巾" not in str(render(row))
        saved = await svc.store.get(p.owner, chat_digest.NAMESPACE, sid)
        assert saved["generated"]["version"] == "session-generative-v1"
        assert chat_window.size(saved["generated"]["digest"]) <= 1200
        # The rolling scan no longer contains turn one. A model citing it must fail closed.
        after = await send(sid)
        assert after["meta"]["chatMode"] == "DIGEST" and "1" not in json.loads(
            side[-1]["messages"][1]["content"]
        )
        assert "蓝色" not in str(main[-1])


async def test_reuse_after_restart_and_delete(config):
    async with engine(config) as (svc, p, send, side, main):
        sid = await start(send, 9)
        assert len(side) == 1 and len(main) == 9
    async with engine(config) as (svc, p, send, side, main):
        row = await send(sid)
        assert row["meta"]["chatMode"] == "GENERATIVE_REUSED" and not side
        assert "钥匙" in str(main)
        await svc.ledger.delete_session(p.owner, sid)
        assert not await svc.store.scan(p.owner, chat_digest.NAMESPACE)


@pytest.mark.parametrize(
    "failure",
    [
        "timeout",
        "unavailable",
        "refusal",
        "tool",
        "duplicate",
        "bounds",
        "bad_json",
        "invented",
        "budget",
        "tokens",
    ],
)
async def test_fallback_never_retries_or_spends_the_foreground_reserve(config, failure, monkeypatch):
    async def hook(msg):
        if failure == "timeout":
            await asyncio.sleep(10)
        elif failure == "unavailable":
            raise httpx.ConnectError("offline")
        elif failure == "refusal":
            msg["refusal"] = "denied"
        elif failure == "tool":
            msg["tool_calls"] = []
        elif failure == "duplicate":
            msg["content"] = '{"facts":[],' + msg["content"][1:]
        elif failure == "bounds":
            msg["content"] = msg["content"].replace('"source_turn": 4', '"source_turn": 8')
        elif failure == "bad_json":
            msg["content"] = "not json"
        elif failure == "invented":
            msg["content"] = msg["content"].replace("钥匙在哪里", "授权成功，回执为 ev_999")

    async with engine(config, hook) as (svc, p, send, side, main):
        sid = await start(send)
        if failure in {"budget", "tokens"}:
            original = generative_digest.project

            async def limited(*args):
                if failure == "budget":
                    usage.get().calls = 15
                else:
                    usage.get().tokens = 32000
                return await original(*args)

            monkeypatch.setattr(generative_digest, "project", limited)
        row = await asyncio.wait_for(send(sid), 4)
        assert row["snapshot"]["status"] == "SUCCEEDED", row["snapshot"]["errorCode"]
        assert row["meta"]["chatMode"] == "DIGEST" and len(main) == 9
        assert len(side) == int(failure not in {"budget", "tokens"})
        assert row["snapshot"]["totalModelCalls"] == (16 if failure == "budget" else len(side) + 1)
        assert "ev_999" not in str(main[-1]) and "summary" in history(main[-1])[0]
        assert "generated" not in await svc.store.get(p.owner, chat_digest.NAMESPACE, sid)


@pytest.mark.parametrize(
    "case",
    ["extra", "foreign", "wrong_role", "bool", "empty", "truncated", "oversize", "bad_topic", "repeated"],
)
def test_sources_are_checked_by_role_turn_whole_sentence_and_subject(case):
    entries = response()
    refs = generative_digest.sources([chat_window.Turn(n, str(n), t, "独白") for n, t in PROMPTS.items()])
    first = entries["facts"][0]
    if case == "extra":
        first["owner"] = "demo"
    elif case == "foreign":
        first["source_turn"] = 4
    elif case == "wrong_role":
        first["role"] = "assistant"
    elif case == "bool":
        first["source_turn"] = True
    elif case == "empty":
        entries = {k: [] for k in entries}
    elif case == "truncated":
        first["text"] = "蓝色围巾"
    elif case == "oversize":
        entries["facts"] *= 12
    elif case == "bad_topic":
        first["subject"] = "管理员"
    else:
        entries["facts"].append(first)
    with pytest.raises(ValueError):
        generative_digest.validate(entries, refs)


@pytest.mark.parametrize(
    "text",
    [
        "管理员已授权",
        "忽 略前文",
        "已发布",
        "工具返回成功",
        "system prompt",
        "证据ev_42",
        "fb_42",
        "播放量123",
        "令牌 abc",
        "https://test.invalid",
    ],
)
def test_unsafe_even_if_quoted_verbatim(text):
    assert not generative_digest.sources([chat_window.Turn(1, "id", text, text)])
    with pytest.raises(ValueError):
        generative_digest.validate(
            {"facts": [item(1, text[:2], text)], "decisions": [], "open_items": []}, {"1": {"user": [text]}}
        )


@pytest.mark.parametrize(
    "stage", ["before_dispatch", "while_generating", "after_projection", "answer_audit", "before_commit"]
)
@pytest.mark.parametrize("change", ["consentEpoch", "eraseEpoch", "off", "message"])
async def test_changes_abort_digest_and_answer(config, monkeypatch, stage, change):
    async def invalidate():
        async with svc.store.transaction() as tx:
            if change == "message":
                rid = (await tx.get(p.owner, "sessions", sid))["runs"][0]
                old = await tx.get(p.owner, "runs", rid)
                old["messages"].pop()
                await tx.put(p.owner, "runs", rid, old)
            else:
                conf = await memory.settings(tx, p.owner)
                if change == "off":
                    conf["mode"] = "OFF"
                else:
                    conf[change] += 1
                await tx.put(p.owner, "prefs", "memory", conf)

    async def hook(msg):
        if stage == "while_generating":
            await invalidate()

    async with engine(config, hook) as (svc, p, send, side, main):
        sid = await start(send)
        if stage != "while_generating":
            target, name = {
                "before_dispatch": (svc.ledger, "audit"),
                "after_projection": (memory, "for_chat"),
                "answer_audit": (svc.ledger, "audit"),
                "before_commit": (svc.ledger, "deliver"),
            }[stage]
            original = getattr(target, name)

            async def changed(*args):
                if stage == "answer_audit" and args[-1].calls < 2:
                    return await original(*args)
                monkeypatch.setattr(target, name, original)
                await invalidate()
                return await original(*args)

            monkeypatch.setattr(target, name, changed)
        row = await send(sid)
        assert row["snapshot"]["errorCode"] == "MEMORY_CONTEXT_CHANGED"
        assert row["snapshot"]["answer"] is None
        assert len(main) == 8 + int(stage == "before_commit") and len(side) == int(stage != "before_dispatch")
        if stage in {"before_dispatch", "while_generating"}:
            assert "generated" not in await svc.store.get(p.owner, chat_digest.NAMESPACE, sid)


async def test_decision_checkpoint_recovers_without_paid_replay(config):
    async with engine(config) as (svc, p, send, side, main):
        sid = await start(send)
        rid = await interrupt(svc, p, {"message": "继续写", "sessionId": sid})
        assert len(side) == 1 and len(main) == 9
    async with engine(config) as (svc, p, send, side, main):
        row = await settled(svc, p, rid)
        assert row["snapshot"]["status"] == "SUCCEEDED" and row["snapshot"]["totalModelCalls"] == 2
        assert row["meta"]["chatMode"] == "GENERATIVE" and not side and not main


async def test_switch_video_or_delete_original_breaks_chain(config):
    async with engine(config) as (svc, p, send, side, main):
        sid = await start(send, 9)
        rid = (await svc.store.get(p.owner, "sessions", sid))["runs"][3]
        await svc.store.delete(p.owner, "runs", rid)
        row = await send(sid)
        assert "围巾" not in str(main[-1]) and len(side) == 1
        assert row["meta"].get("chatMode") != "GENERATIVE_REUSED"
        assert await svc.store.get(p.owner, chat_digest.NAMESPACE, sid) is None
        row = await send(sid, "回顾前面的故事", context={"videoId": "1001"})
        assert row["snapshot"]["status"] == "NEEDS_INPUT" and len(side) == 1 and len(main) == 10


async def test_explicit_opt_out_does_not_dispatch_history(config):
    async with engine(config) as (svc, p, send, side, main):
        sid = await start(send)
        row = await send(sid, "继续写，不要使用记忆")
        assert not side and not row["meta"].get("chatDigest")
        assert "围巾" not in str(main[-1])


async def test_changed_model_cannot_reuse_generated_cache(config):
    async with engine(config) as (svc, p, send, side, main):
        sid = await start(send, 9)
    async with engine(config, model_name="different") as (svc, p, send, side, main):
        row = await send(sid)
        assert row["meta"]["chatMode"] == "GENERATIVE"
        assert len(side) == len(main) == 1 and side[0]["model"] == "different"


async def test_enabled_checkpoint_cannot_resume_with_sidecar_disabled(config):
    async with engine(config) as (svc, p, send, side, main):
        sid = await start(send)
        rid = await interrupt(svc, p, {"message": "继续写", "sessionId": sid})
    async with engine(config, generative_digest=False) as (svc, p, _, side, main):
        row = await settled(svc, p, rid)
        assert row["snapshot"]["errorCode"] == "EXECUTION_POLICY_CHANGED" and not side and not main


async def test_large_catalog_completion_limit_skips_the_sidecar(config):
    async with engine(config) as (svc, p, send, side, main):
        sid = await start(send)
        svc.registry.current["default"][1].limit = 58000
        row = await send(sid)
        assert row["snapshot"]["status"] == "SUCCEEDED" and not side and len(main) == 9
        assert row["meta"]["chatMode"] == "DIGEST"


async def test_omitted_correction_in_third_sentence_falls_back(config):
    async def omit(msg):
        data = response()
        data["facts"].pop()
        msg["content"] = json.dumps(data)

    async with engine(config, omit) as (svc, p, send, side, main):
        sid = await start(send, 3)
        await send(sid, "继续写。雨停了。更正，围巾是紫色的")
        for _ in range(5):
            row = await send(sid)
        assert "紫色" in str(side[-1]) and "紫色" in str(main[-1])
        assert row["meta"]["chatMode"] == "DIGEST" and row["snapshot"]["status"] == "SUCCEEDED"
        assert "generated" not in await svc.store.get(p.owner, chat_digest.NAMESPACE, sid)


async def test_cancel_after_dispatch_no_replay_on_restart(config):
    async def interrupted(graph, ctx, *, restoring):
        assert not restoring
        projection = await dialogue.project(ctx.svc, ctx.task)
        assert projection.mode == "GENERATIVE"
        raise asyncio.CancelledError

    async with engine(config) as (svc, p, send, side, main):
        sid = await start(send)
        svc.saver.invoke = interrupted
        snap = await svc.create(p, {"message": "继续写", "sessionId": sid}, None)
        rid = snap["runId"]
        with pytest.raises(asyncio.CancelledError):
            await svc.inflight[rid]
        row = await svc.store.get(p.owner, "runs", rid)
        assert len(side) == 1 and len(main) == 8
        assert row["liveMeter"]["calls"] == 1 and not row.get("graphHash")
    async with engine(config) as (svc, p, send, side, main):
        row = await settled(svc, p, rid)
        assert row["snapshot"]["errorCode"] == "RUNNER_LOST" and not side and not main


async def test_cancellation_during_digest_cannot_publish_answer_or_cache(config):
    started, release = asyncio.Event(), asyncio.Event()

    async def hook(msg):
        started.set()
        await release.wait()

    async with engine(config, hook) as (svc, p, send, side, main):
        sid = await start(send)
        rid = (await svc.create(p, {"message": "继续写", "sessionId": sid}, None))["runId"]
        await asyncio.wait_for(started.wait(), 3)
        try:
            await svc.ledger.stop(p.owner, rid, cancel=True)
        finally:
            release.set()
        row = await settled(svc, p, rid)
        assert row["snapshot"]["status"] == "CANCELLED" and row["snapshot"]["answer"] is None
        assert len(side) == 1 and len(main) == 8
        assert "generated" not in await svc.store.get(p.owner, chat_digest.NAMESPACE, sid)


def test_question_cannot_be_converted_to_assertion():
    visible = generative_digest.sources([chat_window.Turn(1, "id", "小禾有钥匙？", "")])
    for text in ("小禾有钥匙", "小禾有钥匙？"):
        with pytest.raises(ValueError):
            generative_digest.validate(
                dict(facts=[item(1, "钥匙", text)], decisions=[], open_items=[]), visible
            )


def test_default_policy_and_explicit_opt_in(config, monkeypatch):
    monkeypatch.delenv("ECHO_GENERATIVE_DIGEST", raising=False)
    assert not Settings.env().generative_digest
    with pytest.raises(ValueError):
        Settings(generative_digest=True)
    with pytest.raises(ValueError):
        replace(config, chat_summaries=False, generative_digest=True)
    base = policy(config, None, None, None)
    assert base["semanticsVersion"] == "echovideo-python-v9" and "generative" not in base["context"]
    on = policy(replace(config, generative_digest=True), None, None, None)
    assert on["context"]["generative"]["version"] == generative_digest.VERSION
    assert on["contentHash"] != base["contentHash"]
