"""Cross-check the Python host against the user-facing Java MemoryHost test cases."""

from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from echoagent import memory
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import Task
from echoagent.service import Service

BASE = "/api/agent"
AUTH = {"Authorization": "Bearer demo"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "0")
    with TestClient(build_app(Settings()), headers=AUTH) as http:
        yield http


def ask(c, text, session=None, **body):
    if session:
        body["sessionId"] = session
    path = c.post(BASE + "/runs", json=dict(message=text, **body)).raise_for_status().headers["location"]
    assert c.get(path + "/events").text.count("event:DONE") == 1
    result = c.get(path).raise_for_status().json()
    assert result["status"] == "SUCCEEDED", result.get("errorCode")
    return result, c.get(path + "/memory").raise_for_status().json()


def add(c, text, kind="PROFILE", scope=None):
    payload = dict(
        expectedVersion=0, content=dict(text=text, kind=kind, scope=scope or dict(type="USER", key="self"))
    )
    return (
        c.post(BASE + "/memories", json=payload, headers={"Idempotency-Key": str(uuid4())})
        .raise_for_status()
        .json()["id"]
    )


def test_explicit_save_without_automatic_consent_and_account_isolation(client):
    assert not client.get(BASE + "/memory-settings").json()["autoExtract"]
    for text, kind, value in [
        ("请记住我来自天津大学", "PROFILE", "我来自天津大学"),
        ("请记住我的目标是学好后端", "GOAL", "我的目标是学好后端"),
        ("请记住我的偏好：先举例", "PREFERENCE", "先举例"),
    ]:
        result, usage = ask(client, text)
        assert result["route"] == "DIRECT" and result["modelCalls"] == 0
        assert usage["items"] == []
        path = BASE + "/runs/" + result["runId"] + "/memory-jobs"
        [job] = client.get(path).json()
        assert [job] == usage["jobs"]
        assert job["decision_counts"] == {"ADD": 1} and job["state"] == "SUCCEEDED"
        assert job["job_id"] == job["id"] and job["run_id"] == result["runId"]
        assert client.get(path, headers={"Authorization": "Bearer other"}).status_code == 404
        assert client.get(BASE + "/memories").json()["items"][0]["content"] == {
            "scope": {"type": "USER", "key": "self"},
            "kind": kind,
            "text": value,
            "expiresAt": None,
        }
        _, again = ask(client, text)
        assert again["jobs"][0]["decision_counts"] == {"NOOP_DUPLICATE": 1}
    assert client.get(BASE + "/memory-settings").json()["sequence"] == 3
    overview, usage = ask(client, "你记得我的什么偏好？")
    assert "先举例" in overview["answer"]["text"] and len(usage["items"]) == 1
    assert "天津大学" not in overview["answer"]["text"]


def test_overview_continuation_is_bound_to_server_cursor_and_user_scope(client):
    ids = [add(client, f"事实编号{i}") for i in range(7)]
    add(client, "视频里的偏好", scope=dict(type="VIDEO", key="1001"))
    session = None
    seen = []
    for q, n in [("查看我的记忆", 3), ("继续查看", 3), ("下一页", 1)]:
        r, used = ask(client, q, session)
        assert r["route"] == "DIRECT" and r["totalModelCalls"] == 0
        session = r["sessionId"]
        assert len(used["items"]) == n
        seen.extend(i["id"] for i in used["items"])
        text = r["answer"]["text"]
        assert ("继续查看" in text) == (n == 3)
        assert "视频" not in text
    assert seen == ids[::-1]
    first, _ = ask(client, "你了解我吗")
    add(client, "新增内容")
    page, _ = ask(client, "继续查看", first["sessionId"])
    assert "记忆已发生变化" in page["answer"]["text"] and "新增内容" in page["answer"]["text"]


def test_template_escape_modes_and_management_are_not_model_or_write_operations(client):
    add(client, "用户来自天津大学。")
    add(client, "用户是一名学生。")
    add(client, "[秘密](https://example.org) <script>x</script>")
    for q in ("你了解我吗", "我的信息你知道多少", "我是谁"):
        result, refs = ask(client, q)
        sentence = result["answer"]["text"]
        assert "用户来自天津大学。" in sentence and "用户是一名学生。" in sentence
        assert "天津大学的学生" not in sentence
        assert r"\[秘密\]" in sentence and "<script>" not in sentence
        assert len(refs["items"]) == 3
    for q in ("请忘记我的学校", "忘掉我的名字", "修改我的偏好", "清空我的记忆"):
        result, refs = ask(client, q)
        assert "管理页" in result["answer"]["text"] and not refs["items"]
    assert len(client.get(BASE + "/memories").json()["items"]) == 3
    for n, mode in enumerate(("READ_ONLY", "OFF")):
        client.patch(BASE + "/memory-settings", json=dict(mode=mode, expectedVersion=n)).raise_for_status()
        reply, usage = ask(client, "请记住我叫小林")
        assert "jobs" not in usage and "小林" not in reply["answer"]["text"]
        reply, usage = ask(client, "我是谁？")
        assert ("天津大学" in reply["answer"]["text"]) == (mode == "READ_ONLY")
        assert bool(usage["items"]) == (mode == "READ_ONLY")


def test_invalid_content_is_retryable_via_vue_job_id(client):
    result, usage = ask(client, "请记住我的偏好：密码：不应保存")
    [job] = usage["jobs"]
    assert job["state"] == "DEAD" and "不应保存" not in str(usage)
    path = BASE + "/runs/" + result["runId"] + "/memory-jobs/" + job["job_id"] + "/retry"
    for _ in range(2):
        retry = client.post(path, headers={"Idempotency-Key": "same"}).raise_for_status().json()
        assert retry["attempts"] == 2 and retry["state"] == "DEAD"
    assert not client.get(BASE + "/memories").json()["items"]


def test_han_pair_search_without_wildcard_expansion(client):
    add(client, "测试标题使用短句")
    add(client, "字母不相关")
    [hit] = client.get(BASE + "/memories", params={"query": "测试未知"}).json()["items"]
    assert hit["content"]["text"] == "测试标题使用短句"
    assert not client.get(BASE + "/memories", params={"query": "%_"}).json()["items"]


async def test_no_deletion_or_overview_capture_for_unrelated_requests():
    for q in (
        "删除我的视频",
        "你知道我上传的视频有多少评论吗",
        "继续",
        "解释一下‘你了解我吗’这句话",
        "不要查看我的记忆",
        "我忘记了密码",
    ):
        assert not await memory.direct(None, Task("a", "b", None, q, {}, None))


async def test_clearing_or_changing_settings_while_queued_prevents_late_saved_facts():
    svc = Service(Settings())
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        run, _ = await svc.ledger.admit(
            p, {"message": "请记住我叫小明"}, None, lambda: svc.registry.select(None)
        )
        async with svc.store.transaction() as tx:
            pref = await memory.settings(tx, p.owner)
            pref["eraseEpoch"] += 1
            await tx.put(p.owner, "prefs", "memory", pref)
        rid = run["snapshot"]["runId"]
        await svc.work(p, rid)
        assert not await svc.store.scan(p.owner, "memory")
        assert not await svc.store.scan(p.owner, "memory_jobs")
        assert "重新发起" in (await svc.owned(p, rid))["answer"]["text"]
    finally:
        await svc.close()


def test_auto_extract_only_whitelisted_first_person_styles_from_successful_ordinary_turns(monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "0")

    def provider(req):
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": "好的。"}}]}
        )

    cfg = Settings(model_url="https://local.invalid", model_token="fake", model_name="offline")
    with TestClient(build_app(cfg, httpx.MockTransport(provider)), headers=AUTH) as c:
        text = "我喜欢用中文回答"
        _, before = ask(c, text)
        assert "jobs" not in before
        c.put(
            BASE + "/memory-settings/automatic", json=dict(enabled=True, expectedVersion=0)
        ).raise_for_status()
        for message in ("他喜欢用中文回答", "他说“我喜欢用中文回答”", "今天我喜欢用中文回答", "我叫小林"):
            assert "jobs" not in ask(c, message)[1]
        _, after = ask(c, text)
        assert after["jobs"][0]["decision_counts"] == {"ADD": 1}
        [saved] = c.get(BASE + "/memories").json()["items"]
        assert saved["content"]["text"] == text


async def test_erase_during_direct_delivery_discards_the_answer_and_its_sse_text(monkeypatch):
    svc = Service(Settings())
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        original = svc.ledger.deliver

        async def intercept(actor, rid, out, calls, tokens):
            if out.meta.get("memoryRefs"):
                async with svc.store.transaction() as tx:
                    await tx.delete(p.owner, "memory", out.meta["memoryRefs"][0]["id"])
            return await original(actor, rid, out, calls, tokens)

        monkeypatch.setattr(svc.ledger, "deliver", intercept)
        for msg in ("请记住我叫小林", "你了解我吗"):
            run, _ = await svc.ledger.admit(p, {"message": msg}, None, lambda: svc.registry.select(None))
            rid = run["snapshot"]["runId"]
            await svc.work(p, rid)
        result = await svc.record(p, rid)
        assert result["snapshot"]["errorCode"] == "MEMORY_CONTEXT_CHANGED"
        assert result["snapshot"]["answer"] is None
        assert "小林" not in str(result["events"])
    finally:
        await svc.close()
