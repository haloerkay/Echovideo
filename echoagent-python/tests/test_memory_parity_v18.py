"""Local HTTP and store checks against Java's memory ledger and recall plan."""

import asyncio
from uuid import uuid4

import httpx
import pytest

from echoagent import memory, memory_policy
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.store import docs


@pytest.fixture
async def account(monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "0")
    app = build_app(Settings())
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://local/api/agent/",
            transport=httpx.ASGITransport(app=app),
            headers={"Authorization": "Bearer demo"},
        ) as client,
    ):
        svc = app.state.service
        yield client, svc, (await svc.bridge.principal("demo")).owner


def change(text, version=0, scope=None):
    return dict(
        content=dict(text=text, scope=scope or dict(type="USER", key="self"), kind="PREFERENCE"),
        expectedVersion=version,
    )


def key(label=None):
    return {"Idempotency-Key": label or str(uuid4())}


async def append(c, text, **fields):
    return (await c.post("memories", json=change(text, **fields), headers=key())).raise_for_status().json()


async def ask(c, svc, text, session=None):
    response = await c.post("runs", json=dict(message=text, sessionId=session))
    path = response.raise_for_status().headers["location"].removeprefix("/api/agent/")
    if task := svc.inflight.get(response.json()["runId"]):
        await task
    row = (await c.get(path)).raise_for_status().json()
    assert row["status"] == "SUCCEEDED" and row["totalModelCalls"] == 0
    return path, row


async def test_last_slot_serializes_per_owner_across_scopes_and_replays_without_charge(account):
    c, svc, owner = account
    topic = (await c.post("memory-topics", json={"name": "分组"})).json()["id"]
    seed = await append(c, "第一条", scope=dict(type="TOPIC", key=topic))
    item = await svc.store.get(owner, "memory", seed["id"])
    # Bulk-create the rest of an account with exactly one slot left.
    batch = []
    for sequence in range(2, 1000):
        mid = str(uuid4())
        body = dict(item, id=mid, sequence=sequence)
        batch.append(dict(owner=owner, namespace="memory", name=mid, body=body))
    async with svc.store.transaction() as tx:
        await tx.execute(docs.insert(), batch)
        conf = await memory.settings(tx, owner)
        await tx.put(owner, "prefs", "memory", dict(conf, sequence=999))

    def post(label):
        return c.post("memories", json=change(label), headers=key(label))

    a, b = await asyncio.gather(post("left"), post("right"))
    assert sorted([a.status_code, b.status_code]) == [200, 429]
    win, fail = (a, b) if a.status_code == 200 else (b, a)
    assert fail.json()["code"] == "MEMORY_QUOTA_EXCEEDED"
    assert win.json()["sequence"] == 1000
    assert (await post(win.request.headers["Idempotency-Key"])).json() == win.json()
    url = "memories/" + win.json()["id"]
    edited = await c.patch(url, json=change("允许修改", version=1), headers=key())
    assert edited.json()["sequence"] == 1001
    other = await c.post(
        "memories", json=change("独立账号"), headers={**key(), "Authorization": "Bearer other"}
    )
    assert other.json()["sequence"] == 1
    assert (await c.delete(url + "?expectedVersion=2", headers=key())).status_code == 200
    assert (await post(fail.request.headers["Idempotency-Key"])).json()["sequence"] == 1003


async def test_expiry_prevents_revival_but_releases_slot_and_allows_delete(account, monkeypatch):
    c, svc, owner = account
    monkeypatch.setattr(memory_policy, "PERSONAL_MAX_ITEMS", 1)
    mid = (await append(c, "过期的记忆"))["id"]
    async with svc.store.transaction() as tx:
        old = await tx.get(owner, "memory", mid)
        old["content"]["expiresAt"] = "2001-01-01T00:00:00Z"
        await tx.put(owner, "memory", mid, old)
    url = "memories/" + mid
    assert (await c.get(url)).status_code == 404
    update = await c.patch(url, json=change("新正文", 1), headers=key())
    assert update.status_code == 404 and update.json()["code"] == "MEMORY_NOT_FOUND"
    assert (await append(c, "同一用户新建"))["sequence"] == 2
    assert (await c.delete(url + "?expectedVersion=1", headers=key())).status_code == 200
    assert await svc.store.get(owner, "memory", mid) is None


async def test_zero_version_cannot_update_and_changed_version_conflicts(account):
    c, _, _ = account
    mid = (await append(c, "旧值"))["id"]
    for version, code in [(0, 409), (2**63, 400), (2, 409)]:
        result = await c.patch(f"memories/{mid}", json=change("新值", version), headers=key())
        assert result.status_code == code
    assert (await c.get("memory-settings")).json()["sequence"] == 1


async def test_chat_batch_uses_same_limit_before_any_mutation_and_records_retry(account, monkeypatch):
    c, svc, owner = account
    monkeypatch.setattr(memory_policy, "PERSONAL_MAX_ITEMS", 1)
    path, _ = await ask(c, svc, "记住我叫小林；我的目标是写作")
    [job] = (await c.get(path + "/memory-jobs")).json()
    assert (job["state"], job["error_code"]) == ("DEAD", "MEMORY_QUOTA_EXCEEDED")
    assert not await svc.store.scan(owner, "memory")
    assert not await svc.store.scan(owner, "memory_origins")
    assert (await c.get("memory-settings")).json()["sequence"] == 0
    monkeypatch.setattr(memory_policy, "PERSONAL_MAX_ITEMS", 2)
    retry = path + f"/memory-jobs/{job['job_id']}/retry"
    for _ in range(2):
        receipt = (await c.post(retry, headers=key("again"))).raise_for_status().json()
        assert receipt["decision_counts"] == {"ADD": 2}
        assert receipt["attempts"] == 2 and receipt["state"] == "SUCCEEDED"
    assert (await c.get("memory-settings")).json()["sequence"] == 2


async def test_duplicate_and_correction_do_not_consume_a_new_slot(account, monkeypatch):
    c, svc, _ = account
    monkeypatch.setattr(memory_policy, "PERSONAL_MAX_ITEMS", 1)
    for phrase, decision in [("小林", "ADD"), ("小林", "NOOP_DUPLICATE"), ("小雨", "SUPERSEDE_AUTO")]:
        path, _ = await ask(c, svc, "请记住我叫" + phrase)
        [job] = (await c.get(path + "/memory-jobs")).json()
        assert job["decision_counts"] == {decision: 1}
    [entry] = (await c.get("memories")).json()["items"]
    assert entry["content"]["text"] == "我叫小雨" and entry["version"] == 2


async def test_topic_name_uses_original_spelling_and_code_point_limit(account):
    c, _, _ = account
    first = (await c.post("memory-topics", json={"name": "  ＤＥＭＯ  "})).json()
    same = await asyncio.gather(
        *(c.post("memory-topics", json={"name": name}) for name in ("demo", "Demo", "Ｄemo"))
    )
    assert all(r.json() == first for r in same)
    assert (await c.get("memory-topics")).json() == [dict(first, name="ＤＥＭＯ")]
    assert (await c.post("memory-topics", json={"name": "𠀀" * 40})).status_code == 200
    for invalid in ("𠀀" * 41, " " + "a" * 40, "中\n文", " "):
        assert (await c.post("memory-topics", json={"name": invalid})).status_code == 400


async def test_topic_list_sorted_and_limited_without_changing_authorized_ids(account):
    c, svc, owner = account
    async with svc.store.transaction() as tx:
        for i in reversed(range(101)):
            mid = str(uuid4())
            await tx.put(owner, "topics", mid, dict(id=mid, name=f"主题{i:03}"))
            if i == 100:
                outside = mid
    topics = (await c.get("memory-topics")).json()
    assert [t["name"] for t in topics] == [f"主题{i:03}" for i in range(100)]
    assert (await c.post("memory-topics", json={"name": "主题100"})).json()["id"] == outside
    assert (await c.get("memory-topics", headers={"Authorization": "Bearer other"})).json() == []


async def test_legacy_aliases_require_unambiguous_spelling(account):
    c, svc, owner = account
    async with svc.store.transaction() as tx:
        for name in ("hello", "ｈｅｌｌｏ"):
            mid = str(uuid4())
            await tx.put(owner, "topics", mid, dict(id=mid, name=name))
    exact = await c.post("memory-topics", json={"name": "ｈｅｌｌｏ"})
    assert exact.json()["id"] == mid
    assert (await c.post("memory-topics", json={"name": "ｈello"})).status_code == 409


async def test_search_word_boundaries_han_and_keyword_budget(account):
    c, _, _ = account
    for text in ("theater", "ＴＨＥ! opera", "只看字幕", "𠀀𠀁", "ＡＢＣ_DEF", "50%"):
        await append(c, text)
    for term, expected in (
        ("the", ["ＴＨＥ! opera"]),
        ("Ｔｈｅ，１２", ["ＴＨＥ! opera"]),
        ("opera", ["ＴＨＥ! opera"]),
        ("字幕内容", ["只看字幕"]),
        ("只听", ["只看字幕"]),
        ("𠀀字", ["𠀀𠀁", "只看字幕"]),
        ("abc", ["ＡＢＣ_DEF"]),
        ("def", ["ＡＢＣ_DEF"]),
        ("%_", []),
        ("50", ["50%"]),
        (" ".join([f"x{i}" for i in range(16)] + ["the"]), []),
        (" ".join([f"x{i}" for i in range(15)] + ["the"]), ["ＴＨＥ! opera"]),
    ):
        response = (await c.get("memories", params={"query": term})).raise_for_status().json()
        assert [item["content"]["text"] for item in response["items"]] == expected
    assert memory_policy.keywords("中文教学", 3) == {"中文教学", "中", "中文"}
    assert memory_policy.keywords("x" * 32, 16) == {"x" * 32}
    assert not memory_policy.keywords("x" * 33, 16)


async def test_pagination_keeps_the_same_query_and_user_scope(account):
    c, _, _ = account
    for i in range(4):
        await append(c, f"Ｔｅｓｔ {i}")
    first = (await c.get("memories", params={"query": "test", "limit": 2})).json()
    assert first["moreAvailable"] and first["nextBeforeSequence"] == 3
    second = (await c.get("memories", params={"query": "test", "beforeSequence": 3})).json()
    assert [entry["sequence"] for entry in second["items"]] == [2, 1]
    assert not second["moreAvailable"]
    other = await c.get("memories", params={"query": "test"}, headers={"authorization": "Bearer other"})
    assert other.json()["items"] == []


@pytest.mark.parametrize(
    "question,reply",
    [
        ("你认识我吗？", "还有呢"),
        ("我的资料", "请继续看"),
        ("你对我有多少了解", "还有吗？"),
        ("你保存了我的哪些偏好", "请下一页"),
        ("说说你记住的信息", "请继续"),
    ],
)
async def test_overview_and_continuations_use_verified_cursor(account, question, reply):
    c, svc, _ = account
    for i in range(4):
        await append(c, f"编号{i}")
    _, first = await ask(c, svc, question)
    assert first["route"] == "DIRECT" and "编号0" not in first["answer"]["text"]
    assert "编号3" in first["answer"]["text"]
    _, second = await ask(c, svc, reply, first["sessionId"])
    assert second["route"] == "DIRECT" and "编号0" in second["answer"]["text"]
    assert "编号1" not in second["answer"]["text"]


@pytest.mark.parametrize("text", ["不要查看我的资料", "“我的资料”", "请说明记忆功能", "我的资料有什么用途"])
def test_no_direct_overview_from_quotes_or_questions_about_the_feature(text):
    assert not memory._OVERVIEW.fullmatch(text)
