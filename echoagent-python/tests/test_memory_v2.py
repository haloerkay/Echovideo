from uuid import uuid4

from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.config import Settings

BASE = "/api/agent"
BOB = {"Authorization": "Bearer demo-bob"}


def memory(text="回答请优先使用短句", version=0, scope=None):
    return {
        "content": {"text": text, "kind": "PREFERENCE", "scope": scope or {"type": "USER", "key": "self"}},
        "expectedVersion": version,
    }


def key(value):
    return {"Idempotency-Key": value}


def test_disabled_api_does_not_create_or_queue_jobs(monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "0")
    with TestClient(build_app(Settings()), headers=BOB) as client:
        for path in (
            "/memory-settings",
            "/memory-topics",
            "/memories",
            "/runs/" + str(uuid4()) + "/memory-jobs",
        ):
            assert client.get(BASE + path).status_code == 404
        assert client.post(BASE + "/memories", json=memory(), headers=key("a")).status_code == 404
        monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
        assert not client.get(BASE + "/memories").json()["items"]


ENTRY = BASE + "/memories"
PREFS = BASE + "/memory-settings"
TOPICS = BASE + "/memory-topics"


def task(client, message):
    path = client.post(BASE + "/runs", json={"message": message}).headers["location"]
    client.get(path + "/events").raise_for_status()
    assert client.get(path).json()["status"] == "SUCCEEDED"
    return path


def test_legacy_receipts_delete_and_reset_replay():
    with TestClient(build_app(Settings()), headers=BOB) as client:
        create = client.post(ENTRY, json=memory(), headers=key("create")).json()
        mid = create["id"]
        url = ENTRY + "/" + mid
        assert create == dict(action="CREATED", id=mid, sequence=1, version=1)
        created = client.get(url).json()
        update = client.patch(url, json=memory("更改后的偏好", 1), headers=key("update")).json()
        assert update == dict(action="UPDATED", id=mid, sequence=2, version=2)
        assert created["createdAt"] != client.get(url).json()["createdAt"]
        assert client.patch(url, json=memory("旧版", 1), headers=key("stale")).status_code == 409
        assert client.delete(url + "?expectedVersion=0", headers=key("zero")).status_code == 400
        for _ in range(2):
            assert client.delete(url + "?expectedVersion=2", headers=key("delete")).json() == dict(
                action="DELETED", id=mid, sequence=3, version=2
            )
        assert client.get(url).status_code == 404
        assert client.get(PREFS).json()["eraseEpoch"] == 1
        second = client.post(ENTRY, json=memory(), headers=key("create2")).json()
        for _ in range(2):
            assert client.post(ENTRY + "/reset", headers=key("reset")).json() == dict(
                id="00000000-0000-0000-0000-000000000000", action="RESET", sequence=5, version=0
            )
        assert client.get(PREFS).json()["eraseEpoch"] == 2
        assert client.post(ENTRY, json=memory(), headers=key("create2")).json() == second
        assert client.get(ENTRY).json() == dict(items=[], moreAvailable=False, nextBeforeSequence=0)
        assert client.post(ENTRY, json=memory("冲突"), headers=key("create2")).status_code == 409


def test_scope_checks_topics_and_pagination():
    with TestClient(build_app(Settings()), headers=BOB) as client:
        for val in ("Alpha", " alpha ", "ALPHA"):
            response = client.post(TOPICS, json={"name": val})
            if val == "Alpha":
                first = response.json()
            assert response.json() == first
        assert client.post(TOPICS, json={"name": "字" * 41}).status_code == 400
        topic = {"type": "TOPIC", "key": first["id"]}
        assert client.post(ENTRY, json=memory(scope=topic), headers=key("new")).status_code == 200
        assert (
            client.get(ENTRY, params={"scopeType": "TOPIC", "scopeKey": str(uuid4())}).json()["items"] == []
        )
        client.post(ENTRY + "/reset", headers=key("reset"))
        assert client.get(TOPICS).json() == [{**first, "name": "Alpha"}]
        assert client.get(TOPICS, headers={"Authorization": "Bearer other"}).json() == []
        for i in range(3):
            client.post(ENTRY, json=memory("Hello " + str(i)), headers=key(f"k{i}")).raise_for_status()
        a = client.get(ENTRY, params={"query": " hello ", "limit": 2}).json()
        assert [row["content"]["text"] for row in a["items"]] == ["Hello 2", "Hello 1"]
        assert a["moreAvailable"] and a["nextBeforeSequence"] == a["items"][-1]["sequence"]
        b = client.get(ENTRY, params={"beforeSequence": a["nextBeforeSequence"]}).json()
        assert len(b["items"]) == 1 and not b["moreAvailable"] and b["nextBeforeSequence"] == 0
        for params in ({"limit": 51}, {"beforeSequence": 0}, {"query": "字" * 86}):
            assert client.get(ENTRY, params=params).status_code == 400
        expired = memory()
        expired["content"]["expiresAt"] = "2000-01-01T00:00:00Z"
        assert client.post(ENTRY, json=expired, headers=key("expired")).status_code == 400
        assert client.get(PREFS).json()["sequence"] == 5


def test_mode_noop_and_consent_counter(monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "1")
    with TestClient(build_app(Settings()), headers=BOB) as client:
        got = client.post(ENTRY, json=memory(), headers=key("first")).json()
        old = client.get(PREFS).json()
        assert old["autoExtract"] and old["version"] == 0
        assert client.patch(PREFS, json={"mode": "ON", "expectedVersion": 0}).json() == old
        for i in range(2):
            update = client.put(PREFS + "/automatic", json={"enabled": False, "expectedVersion": i}).json()
            assert update["consentEpoch"] == update["version"] == i + 1
        for version, mode in enumerate(["READ_ONLY", "OFF"], 2):
            client.patch(PREFS, json={"mode": mode, "expectedVersion": version}).raise_for_status()
            result = client.post(ENTRY, json=memory(), headers=key("blocked"))
            assert result.status_code == 400 and result.json()["code"] == "MEMORY_DISABLED"
            assert client.get(ENTRY + "/" + got["id"]).status_code == 200
        assert (
            client.delete(ENTRY + "/" + got["id"] + "?expectedVersion=1", headers=key("delete")).status_code
            == 200
        )


def test_run_boundary_and_job_visibility():
    with TestClient(build_app(Settings()), headers=BOB) as client:
        client.post(ENTRY, json=memory(), headers=key("first")).raise_for_status()
        url = task(client, "你能做什么？")
        client.post(ENTRY, json=memory("下一轮"), headers=key("next")).raise_for_status()
        assert client.get(url + "/memory").json() == {"items": [], "snapshotSequence": 1}
        assert client.get(url + "/memory-jobs").json() == []
        assert client.get(url + "/memory", headers={"Authorization": "Bearer other"}).status_code == 404
        bad = client.post(url + "/memory-jobs/" + str(uuid4()) + "/retry", headers=key("missing"))
        assert bad.status_code == 400 and bad.json()["code"] == "MEMORY_SOURCE_UNAVAILABLE"
        client.put(PREFS + "/automatic", json={"expectedVersion": 0, "enabled": True}).raise_for_status()
        failed = task(client, "记住我的偏好：密码：禁止保存")
        job = client.get(failed + "/memory-jobs").json()[0]
        assert job["status"] == "FAILED" and job["attempts"] == 1
        retry = failed + "/memory-jobs/" + job["id"] + "/retry"
        for _ in range(2):
            assert client.post(retry, headers=key("retry")).json()["attempts"] == 2
        client.post(ENTRY + "/reset", headers=key("forget")).raise_for_status()
        assert client.get(failed + "/memory-jobs").json() == []
        assert not client.get(ENTRY).json()["items"]
