import asyncio
from dataclasses import replace
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.rollout import ENDPOINTS, Config, Routes, account, build_router

SITE = "https://site.example/api"
API = "/api/agent"
RUN = str(uuid4())
SESSION = str(uuid4())
JOB = str(uuid4())
TRACE = uuid4().hex
ALICE = account("t", "8")
HEADERS = {"Authorization": "Bearer alice-token"}


@pytest.fixture
def config(tmp_path):
    return Config(
        "sqlite+aiosqlite:///" + str(tmp_path / "route.db"),
        SITE,
        "https://java.example",
        "https://py.example",
    )


async def offline(cfg, action, data=None):
    routes = Routes(cfg)
    try:
        await routes.open()
        return await routes.manage(ALICE, action, data)
    finally:
        await routes.store.close()


def manage(config, action, data=None):
    return asyncio.run(offline(config, action, data))


def manifest(pin):
    return dict(
        account=ALICE,
        epoch=pin["epoch"],
        mutations=pin["mutations"],
        source="java",
        target="python",
        active=0,
        uncertain=0,
        verified=True,
        history=[],
        idempotencyKeys=["legacy"],
    )


class Sites:
    def __init__(self, config):
        self.sent = []
        self.config = config

    async def reply(self, q):
        if q.url.host == "site.example":
            assert q.url.path == "/api/internal/agent/principal"
            uid = {"Bearer alice-token": "8", "Bearer bob": "9"}.get(q.headers["authorization"])
            if not uid:
                return httpx.Response(401)
            return httpx.Response(
                200,
                json=dict(userId=uid, tenantId="t"),
                headers={"set-cookie": "private=secret; Domain=.example"},
            )
        self.sent.append(q)
        for key in ("cookie", "x-user", "x-target"):
            assert key not in q.headers
        if q.headers.get("idempotency-key") == "lost":
            raise httpx.ReadTimeout("accepted but response lost")
        if q.url.path.endswith("/models"):
            raise httpx.ConnectTimeout("fake")
        if q.url.path.endswith("/capabilities"):
            return httpx.Response(302, headers={"Location": "https://redirect.invalid"})
        if q.url.path.endswith("/events"):
            return httpx.Response(
                200, content=b"id:9\nevent:DONE\n\n", headers={"content-type": "text/event-stream"}
            )
        if q.url.path == API + "/runs":
            return httpx.Response(
                202,
                json=dict(runId=RUN, sessionId=SESSION, traceId=TRACE),
                headers={"set-cookie": "x=z", "X-Trace-ID": TRACE},
            )
        if q.url.path.endswith("/notes"):
            return httpx.Response(202, json=dict(jobId=JOB))
        return httpx.Response(200, json={"host": q.url.host})

    def client(self):
        return TestClient(build_router(self.config, httpx.MockTransport(self.reply)), headers=HEADERS)


def test_switch_history_and_ownership(config):
    sites = Sites(config)
    url = API + "/runs"
    path = url + "/" + RUN
    notes = API + "/videos/1001/notes"
    key = "client.supplied-key"
    headers = {"Idempotency-Key": key, "X-User": "other", "X-Target": "py.example", "Cookie": "private=1"}
    with sites.client() as c:
        assert len(ENDPOINTS) == 49
        r = c.post(url, json={"message": "sample"}, headers=headers)
        assert r.status_code == 202 and r.headers["location"] == path
        assert "set-cookie" not in r.headers
        assert c.post(notes, json={}, headers={"Idempotency-Key": "notes-idem"}).status_code == 202
        with pytest.raises(AgentError, match="STORAGE_FENCED"):
            manage(config, "freeze")
    pin = manage(config, "freeze")
    with sites.client() as c:
        for route in (notes, notes + "/" + JOB, API + "/videos/1001/index"):
            assert c.get(route).json()["code"] == "ACCOUNT_FROZEN"
        assert c.post(url, json={}).status_code == 409
        assert c.get(path).status_code == 200
    assert manage(config, "transfer", manifest(pin))["frozen"]
    assert manage(config, "thaw")["writer"] == "python"
    with sites.client() as c:
        for route in (
            path,
            path + "/reports/rp_one/json",
            API + "/traces/" + TRACE + "/records",
            API + "/sessions/" + SESSION + "/messages",
            notes + "/" + JOB + "/document",
        ):
            assert c.get(route).json()["host"] == "java.example"
        assert c.get(path + "/events", headers={"Last-Event-ID": "8"}).text.startswith("id:9")
        assert sites.sent[-1].headers["last-event-id"] == "8"
        assert sites.sent[-1].url.host == "java.example"
        assert c.get(API + "/videos/mine?size=7").json()["host"] == "py.example"
        assert sites.sent[-1].url.query == b"size=7"
        sent = len(sites.sent)
        for previous in (key, "legacy"):
            assert (
                c.post(url, headers={"Idempotency-Key": previous}, json={}).json()["code"]
                == "REQUEST_BOUND_TO_PREVIOUS_WRITER"
            )
        for route in (path + "/cancel", notes + "/" + JOB + "/retry", path + "/creator-draft/confirm"):
            assert c.post(route).json()["code"] == "HISTORY_READ_ONLY"
        for body in (dict(sessionId=SESSION), dict(replyToRunId=RUN), dict(sessionId=str(uuid4()))):
            assert c.post(url, json=body).status_code == 409
        assert len(sites.sent) == sent
        assert c.post(url, json={}, headers={**headers, "Authorization": "Bearer bob"}).status_code == 202
        assert sites.sent[-1].url.host == "java.example"
    raw = config.database.split("///", 1)[1]
    with open(raw, "rb") as db:
        content = db.read()
        assert key.encode() not in content and b"alice-token" not in content


def test_malformed_and_unavailable(config):
    sites = Sites(config)
    with sites.client() as c:
        assert c.get(API + "/models").status_code == 503
        assert c.get(API + "/capabilities").status_code == 502
        assert len(sites.sent) == 2 and all(q.url.host == "java.example" for q in sites.sent)
        assert c.get(API + "/runs/bad").status_code == 400
        assert c.get(API + "/videos/mine", headers={"Authorization": "Bearer expired"}).status_code == 401
        assert c.get(API + "/admin").status_code == 404
        assert c.post(API + "/runs", content='{"sessionId":null,"sessionId":null}').status_code == 400
        assert (
            c.post(
                API + "/runs", headers=[("Idempotency-Key", "one"), ("Idempotency-Key", "two")], json={}
            ).status_code
            == 400
        )
        assert len(sites.sent) == 2


def test_offline_safety(config):
    pin = manage(config, "freeze")
    data = manifest(pin)
    for k, v in {
        "account": "others",
        "active": 1,
        "uncertain": 1,
        "epoch": 2,
        "mutations": True,
        "verified": False,
        "target": "java",
        "history": ["notes/bad"],
    }.items():
        with pytest.raises(ValueError):
            manage(config, "transfer", {**data, k: v})
        assert manage(config, "show") == pin
    manage(config, "transfer", data)
    with pytest.raises(ValueError):
        manage(config, "transfer", data)
    with pytest.raises(ValueError, match="Origin"):
        manage(replace(config, java="https://other.example"), "show")
    with pytest.raises(AgentError, match="STORAGE_PROFILE_MISMATCH"):
        with TestClient(build_app(Settings(database=config.database))):
            pass


def test_config(config):
    for kw in (
        dict(database="sqlite+aiosqlite:///:memory:?cache=shared"),
        dict(site="http://external.example"),
        dict(java=config.python),
    ):
        with pytest.raises(ValueError):
            replace(config, **kw).validate()
    with TestClient(build_app(Settings(database=config.database))):
        pass
    with pytest.raises(ValueError, match="separate"):
        manage(config, "show")


def test_ambiguous_request_requires_offline_reconciliation(config):
    sites = Sites(config)
    with sites.client() as c:
        res = c.post(API + "/runs", json={}, headers={"Idempotency-Key": "lost"})
        assert res.status_code == 503
        assert len(sites.sent) == 1 and sites.sent[0].url.host == "java.example"
    pin = manage(config, "freeze")
    unresolved = manage(config, "show")["pending"]
    assert len(unresolved) == 1
    with pytest.raises(ValueError, match="Reconcile"):
        manage(config, "transfer", manifest(pin))
    assert manage(config, "show")["pending"] == unresolved
    move = {**manifest(pin), "resolved": sorted(unresolved), "history": ["runs/" + RUN]}
    assert manage(config, "transfer", move)["writer"] == "python"
    assert not manage(config, "show").get("pending")
    manage(config, "thaw")
    with sites.client() as c:
        assert c.get(API + "/runs/" + RUN).json()["host"] == "java.example"
        assert c.post(API + "/runs", json={}, headers={"Idempotency-Key": "lost"}).status_code == 409
