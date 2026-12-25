"""Exercise the actual SQL-backed conversation window across service restarts."""

import json

from test_chat_digest_v7 import chat
from test_chat_digest_v7 import config as config

from echoagent import chat_digest, chat_window


async def test_one_hundred_turns_keep_recent_corrections_without_reviving_evicted_history(config):
    sid = None
    for first, last in ((1, 30), (31, 60), (61, 100)):
        async with chat(config) as (svc, owner, send, requests):
            for n in range(first, last + 1):
                message = {
                    1: "给我写一个小柒在钟楼发现怀表的故事",
                    24: "继续写，更正，怀表其实是银色的",
                    75: "继续写，更正，怀表现在交给小棋了",
                }.get(n, "继续写")
                row = await send(message, sid)
                sid = row["snapshot"]["sessionId"]
                assert row["snapshot"]["status"] == "SUCCEEDED"
                assert row["snapshot"]["turnSeq"] == n
                assert len(requests) == n - first + 1
            payload = requests[-1][1]["content"]
            records = json.loads(payload[payload.index("[") :])
            digest = records[0]
            assert digest["abridged"] and digest["omittedTurns"] > 0
            assert digest["fromTurn"] == max(1, last - chat_digest.SCAN_PAIRS)
            assert digest["throughTurn"] == last - 1 - chat_window.MAX_PAIRS
            assert chat_window.size(records) <= chat_window.MAX_BYTES
            assert chat_window.size([digest]) <= chat_window.SUMMARY_BYTES
            assert ("小柒" in payload) == ("银色" in payload) == (last < 100)
            assert ("交给小棋" in payload) == (last == 100)
            assert len(await svc.store.scan(owner, chat_digest.NAMESPACE)) == 1
    async with chat(config) as (svc, owner, send, requests):
        await send("换个话题，聊聊水彩画", sid)
        await send("继续写", sid)
        assert not any(term in str(requests) for term in ("小柒", "银色", "交给小棋"))
        await svc.ledger.delete_session(owner, sid)
        assert not await svc.store.scan(owner, chat_digest.NAMESPACE)
