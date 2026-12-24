"""Run complete turns through the graph, keeping only attributable dialogue."""

import json

import pytest
from test_native_tools import env as env

from echoagent.dialogue import MAX_BYTES


def messages(seen):
    return json.dumps(seen[-1]["messages"], ensure_ascii=False)


async def test_carry_connected_pairs_then_start_new_topic(env):
    run, _, _, seen = env
    first = await run("起草一份教学大纲", "第一步分辨远近景。")
    sid = first["snapshot"]["sessionId"]
    await run("继续举例", "第二步尝试俯拍。", sessionId=sid)
    row = await run("接着说", "第三步变换位置。", sessionId=sid)
    assert "教学大纲" in messages(seen) and "俯拍" in messages(seen)
    assert row["meta"]["chatPairs"] == 2
    await run("帮我策划一次出游", "安排山中露营。", sessionId=sid)
    assert "教学大纲" not in messages(seen) and "俯拍" not in messages(seen)
    await run("具体点", "先挑一处营地。", sessionId=sid)
    assert "教学大纲" not in messages(seen) and "山中露营" in messages(seen)


async def test_exact_repeat_is_local_and_never_uses_excerpt(env):
    run, _, _, seen = env
    response = "远近景的对比。" * 160
    first = await run("给我写一个故事", response)
    sid = first["snapshot"]["sessionId"]
    result = await run("请逐字复述上一轮的回答", sessionId=sid)
    assert result["snapshot"]["answer"]["text"] == response
    assert result["snapshot"]["modelCalls"] == 0 and len(seen) == 1
    missing = await run("请逐字复述上一轮的回答")
    assert missing["snapshot"]["status"] == "NEEDS_INPUT"
    assert len(seen) == 1


async def test_abridged_utf8_content_is_labeled_and_bounded(env):
    run, _, _, seen = env
    row = await run("想听长一点的故事", "开头" + "星星" * 2400 + "结尾")
    await run("继续写", "天亮了。", sessionId=row["snapshot"]["sessionId"])
    ctx = seen[-1]["messages"][1]["content"]
    payload = ctx[ctx.index("[") :]
    assert len(payload.encode()) <= MAX_BYTES
    assert json.loads(payload)[0]["abridged"] and "结尾" not in payload


async def test_never_traverse_cross_session_or_missing_links(env):
    run, svc, p, seen = env
    other = await run("想听另一个故事", "独立的小岛。")
    row = await run("讲一段旅行经历", "今天走过了海滩。")
    sid = row["snapshot"]["sessionId"]
    previous = await run("再来一个", "还去了山里。", sessionId=sid)
    previous["meta"]["chatParent"] = previous["previous"] = other["snapshot"]["runId"]
    await svc.store.put(p.owner, "runs", previous["snapshot"]["runId"], previous)
    last = await run("继续写", "第二天再出发。", sessionId=sid)
    assert "独立的小岛" not in messages(seen)
    assert "去了山里" in messages(seen)
    assert last["meta"]["chatPairs"] == 1


@pytest.mark.parametrize("unsafe", ["邮箱密码是演示用的", "测试 帐号的密 钥"])
async def test_sensitive_previous_message_excluded(env, unsafe):
    run, _, _, seen = env
    row = await run(unsafe, "不需要提供此信息。")
    await run("继续", "请换个话题。", sessionId=row["snapshot"]["sessionId"])
    assert unsafe not in messages(seen) and "不需要提供此信息" not in messages(seen)


async def test_pair_budget(env):
    run, _, _, seen = env
    row = await run("想一个短故事", "最早的情节。")
    for i in range(6):
        row = await run("继续写", f"情节{i}号。", sessionId=row["snapshot"]["sessionId"])
    assert row["meta"]["chatPairs"] == 4
    assert "最早的情节" not in messages(seen) and "情节0号" not in messages(seen)
    assert "情节1号" in messages(seen) and "情节4号" in messages(seen)
