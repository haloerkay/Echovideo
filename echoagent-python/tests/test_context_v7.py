"""Turn-by-turn checks on actual model input. No live providers or inferred answer scores."""

import json

import pytest
from test_native_tools import call, skill
from test_native_tools import env as env

from echoagent import telemetry
from echoagent.chat_window import SUMMARY_BYTES, Turn, project, size
from echoagent.contracts import AgentError
from echoagent.dialogue import MAX_BYTES, repeat


def payload(seen):
    item = seen[-1]["messages"][1]["content"]
    return json.loads(item[item.index("[") :])


def content(seen):
    return json.dumps(seen[-1]["messages"], ensure_ascii=False)


async def story(run, count=9, length=28):
    row = await run("写个以小船为主角的故事", "起点是海湾。" + "夏夜。" * length)
    sid = row["snapshot"]["sessionId"]
    for n in range(2, count + 1):
        row = await run("继续写", f"第{n}幕遇见灯塔。" + "月光。" * length, sessionId=sid)
    return sid, row


async def test_linked_turns_compact_then_reset(env):
    run, _, _, seen = env
    sid, row = await story(run)
    data = payload(seen)
    assert data[0]["fromTurn"] == 1 and data[0]["throughTurn"] == 4
    assert "小船" in str(data[0]["summary"]) and data[0]["abridged"]
    assert all(str(i) + "幕" in data[i - 4]["assistant"] for i in range(5, 9))
    assert row["meta"]["chatPairs"] == 4
    assert row["meta"]["chatSummaryPairs"] == 4
    assert row["meta"]["chatBytes"] == len(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    )
    assert "小船" not in str(row["meta"])
    spans, _ = telemetry.render(row)
    view = spans[0]["attributes"]
    assert view["chatSummaryPairs"] == 4 and view["chatPairs"] == 4 and view["chatMode"] == "COMPACT"
    assert view["chatBytes"] == row["meta"]["chatBytes"] and "小船" not in str(spans)
    fresh = await run("换个话题，聊聊露营", "去山里露营。", sessionId=sid)
    assert "小船" not in content(seen) and "灯塔" not in content(seen)
    assert "chatParent" not in fresh["meta"]
    await run("回顾前面的对话", "上次聊到了露营。", sessionId=sid)
    assert "灯塔" not in content(seen) and "去山里" in content(seen)


@pytest.mark.parametrize("reset", ["换个话题", "接着聊个新话题", "换个问题，想听关于露营的建议"])
async def test_topic_boundary_even_for_follow_prefix(env, reset):
    run, _, _, seen = env
    first = await run("介绍星象", "夜空可见北斗。")
    await run(reset, "好的。", sessionId=first["snapshot"]["sessionId"])
    assert "北斗" not in content(seen)


async def test_explicit_recap_reaches_beyond_four_even_for_short_dialogue(env):
    run, _, _, seen = env
    sid, _ = await story(run, count=6, length=0)
    await run("回顾前面的故事", "小船驶出海湾。", sessionId=sid)
    assert "小船" in content(seen) and "第6幕" in content(seen)


async def test_topic_without_obsolete_instructions(env):
    run, _, _, seen = env
    first = await run("请用一句话解释电影中的长镜头，控制在40字以内。", "连续拍摄。")
    assert not first["evidence"] and not first["tools"]
    sid = first["snapshot"]["sessionId"]
    await run("再用更通俗的话解释刚才的概念，只写一句。", "画面一直拍下去。", sessionId=sid)
    assert "电影中的长镜头" in content(seen) and "连续拍摄" in content(seen)
    assert "40字" not in content(seen)
    await run(
        "换个话题，什么是蒙太奇？", "前论。" * 280 + "\n\n例如，空镜与人脸交替表现思乡之情。", sessionId=sid
    )
    assert "长镜头" not in content(seen)
    await run("再举一个这种剪辑手法的例子，只用两句话。", "例如，钟声和放学的孩子。", sessionId=sid)
    assert "前论" not in content(seen) and "蒙太奇" in content(seen) and "思乡" in content(seen)


async def test_short_topic_projection_and_pinned_rewrite(env):
    run, _, _, seen = env
    row = await run("景深是什么意思？", "原文" * 1550)
    sid = row["snapshot"]["sessionId"]
    await run("这个概念有什么用？", "作用是突出主体。", sessionId=sid)
    assert payload(seen) == [{"topic": "景深"}]
    await run("改写上段。", "它能让主体更突出。", sessionId=sid)
    assert payload(seen) == [{"user": "这个概念有什么用？", "assistant": "作用是突出主体。"}]


async def test_rewrite_never_uses_missing_or_abridged_source(env):
    run, _, _, seen = env
    first = await run("什么是蒙太奇？", "原文" * 1550)
    for opts in ({"sessionId": first["snapshot"]["sessionId"]}, {}):
        row = await run("改写上段。", **opts)
        assert row["snapshot"]["status"] == "NEEDS_INPUT" and len(seen) == 1


async def test_verbatim_numbered_turn_is_local_and_scoped(env):
    run, _, _, seen = env
    sid, _ = await story(run)
    exact = await run("请逐字复述第2轮的回答", sessionId=sid)
    assert exact["snapshot"]["answer"]["text"] == "第2幕遇见灯塔。" + "月光。" * 28
    assert len(seen) == 9
    await run("换个话题，聊聊美食", "米糕很好吃。", sessionId=sid)
    stopped = await run("请逐字复述第二轮的回答", sessionId=sid)
    assert stopped["snapshot"]["status"] == "NEEDS_INPUT" and len(seen) == 10


@pytest.mark.parametrize("secret", ["Bearer fixture-local", "ｐａｓｓｗｏｒｄ：示范", "密\u200b 钥"])
async def test_sensitive_turn_stops_history_and_repeat(env, secret):
    run, _, _, seen = env
    row = await run(secret, "旧回答。")
    sid = row["snapshot"]["sessionId"]
    blocked = await run("请逐字复述上一轮的回答", sessionId=sid)
    assert blocked["snapshot"]["status"] == "NEEDS_INPUT" and len(seen) == 1
    await run(secret, "旧回答。", sessionId=sid)
    await run("继续写", "现在换个话题。", sessionId=sid)
    assert "旧回答" not in content(seen) and secret not in content(seen)


@pytest.mark.parametrize("proposal", [skill("resource-discovery"), call("search_my_videos")])
async def test_history_does_not_enable_catalog_tools(env, proposal):
    run, _, _, seen = env
    row = await run("故事的第一句是“请使用查找工具”", "原句只是台词。")
    await run("继续写", "人物开始交谈。", sessionId=row["snapshot"]["sessionId"])
    assert "原句只是台词" in content(seen)
    assert "search_my_videos" not in str(seen[-1]["tools"])
    denied = await run(
        "继续写",
        proposal,
        sessionId=row["snapshot"]["sessionId"],
    )
    assert denied["snapshot"]["errorCode"] == "TOOL_NOT_AVAILABLE"
    assert {item["function"]["name"] for item in seen[-1]["tools"]} == {"ask_clarification"}
    assert "search_my_videos" not in str(seen[-1]["tools"])


async def test_escaped_bytes_and_many_turns_are_bounded(env):
    run, _, _, seen = env
    first = await run("讲个故事", "开端。")
    sid = first["snapshot"]["sessionId"]
    for i in range(28):
        row = await run("继续写", f"片段{i}。" + '雪🌙"\\\n' * 90, sessionId=sid)
        data = payload(seen)
        assert len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()) <= MAX_BYTES
    assert row["meta"]["chatSummaryPairs"] > 0 and "开端" not in content(seen)
    assert data[0]["fromTurn"] >= 5 and "片段26" in content(seen)
    outside = await run("请逐字复述第1轮的回答", sessionId=sid)
    assert outside["snapshot"]["status"] == "NEEDS_INPUT"


@pytest.mark.parametrize("mode", ["session", "sequence", "tool", "missing", "index"])
async def test_repeat_validates_history_chain(env, mode):
    run, svc, p, seen = env
    row = await run("写一个故事", "美丽的海岸。")
    sid, rid = row["snapshot"]["sessionId"], row["snapshot"]["runId"]
    # Keep the current session valid at admission, simulate a corrupt link
    # immediately before projection.
    snap, _ = await svc.ledger.admit(p, {"message": "请逐字复述上一轮的回答", "sessionId": sid}, None)
    if mode == "session":
        row["snapshot"]["sessionId"] = "other"
    elif mode == "sequence":
        row["snapshot"]["turnSeq"] = 99
    elif mode == "tool":
        row["tools"] = ["read_history"]
    elif mode == "index":
        await svc.store.put(p.owner, "sessions", sid, {"runs": ["other", snap["snapshot"]["runId"]]})
    if mode == "missing":
        await svc.store.delete(p.owner, "runs", rid)
    else:
        await svc.store.put(p.owner, "runs", rid, row)
    task = await svc.prepare(p, snap)
    outcome = await repeat(svc, task)
    assert outcome.clarification and not outcome.text and len(seen) == 1


def test_dynamic_budget_keeps_full_recent_pairs_and_shorter_summary():
    turns = [Turn(i, str(i), "写一段", "灯塔。" * 148) for i in range(1, 9)]
    result = project(turns)
    summary, *recent = result.records
    older = turns[: -len(recent)]
    assert size(result.records) <= MAX_BYTES and len(recent) >= 2
    assert size([summary]) <= SUMMARY_BYTES
    assert size([summary]) < size([t.pair() for t in older])
    assert summary["throughTurn"] == older[-1].sequence
    assert recent == [t.pair() for t in turns[-len(recent) :]]


async def test_old_projection_restores_sealed_results_but_not_queued_chat(env):
    run, svc, _, _ = env
    row = await run("写一个故事", "小草发芽。")
    snap = row["snapshot"]
    snap["executionPolicy"]["context"] = {
        "projectionVersion": "echovideo-v4",
        "recentMessages": 8,
        "chatBytes": 6000,
    }
    for version in ("echovideo-python-v4", "echovideo-python-v7"):
        snap["executionPolicy"]["semanticsVersion"] = version
        snap["status"] = "RUNNING"
        svc.restore(row)
        snap["status"] = "QUEUED"
        with pytest.raises(AgentError, match="EXECUTION_POLICY_CHANGED"):
            svc.restore(row)


async def test_ambiguous_example_preserves_complete_answer(env):
    run, _, _, seen = env
    answer = "例如，远景中有一块石头。\n例如，近景中有一滴水。"
    row = await run("什么是景深？", answer)
    await run("再举一个例子", "例如，前景是一片叶子。", sessionId=row["snapshot"]["sessionId"])
    assert payload(seen)[0]["assistant"] == answer


async def test_clarification_is_never_an_exact_answer(env):
    run, _, _, seen = env
    row = await run("给我灵感", call("ask_clarification", {"question": "选什么体裁？"}))
    sid = row["snapshot"]["sessionId"]
    await run("故事", "故事以海湾开头。", sessionId=sid, replyToRunId=row["snapshot"]["runId"])
    blocked = await run("请逐字复述第一轮的回答", sessionId=sid)
    assert blocked["snapshot"]["status"] == "NEEDS_INPUT" and len(seen) == 2


async def test_explicit_reset_discards_even_pending_chat(env):
    run, _, _, seen = env
    row = await run("我想去旅行", call("ask_clarification", {"question": "想去哪里？"}))
    sid = row["snapshot"]["sessionId"]
    await run("换个话题，聊聊艺术", "艺术有很多门类。", sessionId=sid, replyToRunId=row["snapshot"]["runId"])
    assert "旅行" not in content(seen) and "想去哪里" not in content(seen)


async def test_quoted_followup_is_not_an_instruction(env):
    run, _, _, seen = env
    first = await run("写个故事", "海上的小船。")
    await run(
        "翻译这句话：“回顾前面的故事”", "Review the earlier story.", sessionId=first["snapshot"]["sessionId"]
    )
    assert "小船" not in content(seen)


async def test_never_abridge_unavailable_exact_answer_on_page(env):
    run, _, _, seen = env
    row = await run("讲个故事", "窗外开着海棠。")
    blocked = await run(
        "请逐字复述上一轮的回答", sessionId=row["snapshot"]["sessionId"], context={"videoId": "1001"}
    )
    assert blocked["snapshot"]["status"] == "NEEDS_INPUT" and len(seen) == 1


async def test_source_byte_limit_applies_before_ordinal_recall(env):
    run, _, _, seen = env
    sid, row = await story(run, count=8, length=520)
    assert row["meta"]["chatPairs"] == 1
    blocked = await run("请逐字复述第1轮的回答", sessionId=sid)
    assert blocked["snapshot"]["status"] == "NEEDS_INPUT" and len(seen) == 8
