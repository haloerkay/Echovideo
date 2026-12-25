"""Use real run/owner transactions, a synthetic loopback embedder and no external provider."""

import asyncio
import json
import os
import secrets
from contextlib import ExitStack
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest
from test_memory_races_v7 import NEWER, OLDER, agent, change
from test_memory_semantic_v7 import FAR, MODEL, NEAR, QUESTION, STYLE, peer, reply
from test_memory_v3 import add, run
from test_recall_v7 import submitted

from echoagent import memory_consolidation as reviews
from echoagent import memory_recall, memory_semantic, memory_sources, memory_vectors
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.store import Tx


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "0")


def options(port, **changes):
    return replace(
        Settings(
            model_url="https://local.invalid",
            model_token="fake",
            model_name="offline",
            memory_vectors=True,
            share_preferences=True,
            memory_embedding_port=port,
            memory_embedding_model=MODEL,
            memory_embedding_dimensions=3,
            memory_consolidation=True,
        ),
        **changes,
    )


@pytest.fixture
def persistent_database(tmp_path, monkeypatch):
    """ECHO_TEST_MEMORY_MYSQL_HOME selects private MySQL for the two restart cases."""
    home = os.environ.get("ECHO_TEST_MEMORY_MYSQL_HOME")
    if not home:
        yield "sqlite+aiosqlite:///" + (tmp_path / "memory.db").as_posix()
        return
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sessioncheck import check

    with TemporaryDirectory(prefix="vector-mysql-") as work, ExitStack() as stack:
        # Supply fresh credentials to the site's isolated launcher. Only its first
        # account (fixture) can create Store tables and delete memory documents.
        writer = secrets.token_hex(24)
        with patch.object(check, "secrets") as source:
            source.token_hex.side_effect = (writer, secrets.token_hex(24), secrets.token_hex(24))
            port, _, sql = stack.enter_context(check.mysql(Path(home).resolve(), Path(work).resolve()))
        assert not sql("SHOW TABLES")
        yield f"mysql+asyncmy://fixture:{writer}@127.0.0.1:{port}/bridgecheck"
        assert sql("SHOW TABLES") == "echo_documents_v1"
    assert not Path(work).exists()


async def owner(svc):
    return await svc.bridge.principal("demo")


async def cache(svc):
    return await svc.store.scan((await owner(svc)).owner, memory_vectors.CACHE)


async def reset(c):
    (await c.post("memories/reset", headers={"Idempotency-Key": "forget"})).raise_for_status()


@pytest.mark.parametrize(
    "change",
    [
        dict(memory_embedding_dimensions=None),
        dict(memory_embedding_dimensions=True),
        dict(memory_embedding_dimensions=1),
        dict(memory_embedding_dimensions=4097),
        dict(memory_embedding_min_cosine=0.89),
        dict(share_preferences=False),
    ],
)
def test_explicit_settings(change):
    assert not Settings().memory_vectors and not Settings().memory_consolidation
    with pytest.raises(ValueError):
        options(8000, **change)


async def test_cache_survives_restart_and_sends_only_new_eligible_items(persistent_database):
    calls = []
    async with peer() as (port, sent, _, _):
        cfg = options(port, database=persistent_database)
        async with agent(calls, cfg) as (c, svc):
            mid = await add(c, NEAR)
            await add(c, STYLE)
            await add(c, "内容只限页面", "VIDEO", "1001")
            await add(c, "我的电话是1234567")
            path = await run(c, svc, QUESTION)
            assert submitted(calls[-1]) == [STYLE, NEAR]
            assert sent[0][2]["input"] == [QUESTION, NEAR]
            data = await cache(svc)
            assert len(data) == 1 and not any(t in str(data) for t in (QUESTION, NEAR, STYLE))
            assert [x["id"] for x in (await c.get(path + "/memory")).json()["items"]][-1] == mid
        async with agent(calls, cfg) as (c, svc):
            assert await cache(svc) == data
            await run(c, svc, QUESTION)
            await add(c, FAR)
            await run(c, svc, QUESTION)
            assert [v[2]["input"] for v in sent[1:]] == [[QUESTION], [QUESTION, FAR]]
            assert submitted(calls[-1]) == [STYLE, NEAR]
            rows = await svc.store.scan((await owner(svc)).owner, "runs")
            assert memory_vectors.summary(rows) == dict(
                embedding_requests=3,
                embedded_candidates=2,
                vector_hits=2,
                no_match_requests=0,
                unnecessary_requests=0,
            )
            assert not any(NEAR in json.dumps(r, ensure_ascii=False) for r in rows.values())
            assert len(await cache(svc)) == 2
            assert all(
                not {"authorization", "cookie", "proxy-authorization"} & headers.keys()
                for _, headers, _ in sent
            )
            await reset(c)
            assert not await cache(svc)


async def test_negative_cases_are_counted_separately_from_weak_matches():
    calls = []
    async with peer() as (port, sent, _, _), agent(calls, options(port)) as (c, svc):
        await add(c, FAR)
        labels = set()
        for prompt in (
            "你好",
            "你能做些什么？",
            "你可以帮我做什么？",
            "先不要使用记忆，给点建议",
            "我手机号是139 0000 1111，请推荐一个套餐",
            "帮我推荐一道烹饪香草的菜",
            "如何给朋友推荐餐馆？",
        ):
            labels.add((await run(c, svc, prompt)).split("/")[-1])
        assert not sent
        await run(c, svc, QUESTION)
        assert len(sent) == 1
        rows = await svc.store.scan((await owner(svc)).owner, "runs")
        assert memory_vectors.summary(rows, labels) == dict(
            embedding_requests=1,
            embedded_candidates=1,
            vector_hits=0,
            no_match_requests=1,
            unnecessary_requests=0,
        )
        assert memory_vectors.summary(rows, rows.keys())["unnecessary_requests"] == 1


async def test_owner_model_dimension_and_integrity_are_part_of_lookup(monkeypatch):
    seen = []
    dimensions = 3

    async def embed(_, body):
        data = json.loads(body)
        seen.append(data["input"])
        return reply([[1] + [0] * (dimensions - 1) for _ in data["input"]], model=data["model"])

    monkeypatch.setattr(memory_semantic, "_request", embed)
    async with agent([], options(8021)) as (c, svc):
        await add(c, NEAR)
        await run(c, svc, QUESTION)
        first = await cache(svc)
        [first_key] = first
        c.headers["authorization"] = "Bearer other"
        await add(c, NEAR)
        await run(c, svc, QUESTION)
        other = await svc.bridge.principal("other")
        assert first_key not in await svc.store.scan(other.owner, memory_vectors.CACHE)
        c.headers["authorization"] = "Bearer demo"
        assert await cache(svc) == first
        o = (await owner(svc)).owner
        await svc.store.put(o, memory_vectors.CACHE, first_key, {**first[first_key], "vector": [0, 1, 0]})
        await run(c, svc, QUESTION)
        assert await cache(svc) == first
        svc.settings = svc.ledger.settings = replace(svc.settings, memory_embedding_model="new-model")
        await run(c, svc, QUESTION)
        [new_key] = await cache(svc)
        assert new_key != first_key
        dimensions = 4
        svc.settings = svc.ledger.settings = replace(svc.settings, memory_embedding_dimensions=4)
        await run(c, svc, QUESTION)
        [last_key] = await cache(svc)
        assert last_key not in (new_key, first_key)
        assert seen == [[QUESTION, NEAR]] * 5


@pytest.mark.parametrize("action", ["delete", "update", "reset", "disable", "source"])
async def test_owner_mutation_invalidates_even_with_feature_later_disabled(action):
    async with peer() as (port, sent, _, _), agent([], options(port)) as (c, svc):
        if action == "source":
            path = await run(c, svc, "请记住我的偏好：" + NEAR)
            sid = (await c.get(path)).json()["sessionId"]
        else:
            mid = await add(c, NEAR)
        await run(c, svc, QUESTION)
        assert len(await cache(svc)) == len(sent) == 1
        svc.settings = svc.ledger.settings = replace(svc.settings, memory_vectors=False)
        if action == "reset":
            await reset(c)
        elif action == "source":
            (await c.delete("sessions/" + sid)).raise_for_status()
        elif action == "disable":
            (await c.patch("memory-settings", json={"mode": "OFF", "expectedVersion": 0})).raise_for_status()
        else:
            await change(c, mid, action)
        assert not await cache(svc)
        assert not await svc.store.scan((await owner(svc)).owner, memory_vectors.CURRENT)


@pytest.mark.parametrize("action", ["update", "reset", "delete"])
async def test_revocation_during_embedding_cannot_restore_deleted_data(action):
    calls = []
    async with peer(wait=True) as (port, _, ready, proceed), agent(calls, options(port)) as (c, svc):
        mid = await add(c, NEAR)
        submitted_run = asyncio.create_task(run(c, svc, QUESTION))
        await asyncio.wait_for(ready.wait(), 5)
        if action == "reset":
            await reset(c)
        else:
            await change(c, mid, action)
        proceed.set()
        result = (await c.get(await submitted_run)).json()
        assert result["errorCode"] == "MEMORY_CONTEXT_CHANGED" and not result["answer"]
        assert not await cache(svc) and not calls


@pytest.mark.parametrize("error", ["invalid", "wrong_dimensions", "model", "timeout", "ambiguous", "weak"])
async def test_invalid_or_unconvincing_embeddings_degrade_to_lexical(monkeypatch, error):
    async def embed(*args):
        if error == "timeout":
            await asyncio.sleep(1)
        if error == "invalid":
            return b"{}"
        if error == "wrong_dimensions":
            return reply([[1, 0]] * 3)
        if error == "weak":
            return reply([[1, 0, 0], [0, 1, 0], [0.89, 0.46, 0]])
        if error == "ambiguous":
            return reply([[1, 0, 0], [0.98, 0.2, 0], [1, 0, 0]])
        return reply([[1, 0, 0]] * 3, model="other")

    assert memory_semantic.TIMEOUT == 0.8 and memory_semantic.MIN_GAP == 0.05
    monkeypatch.setattr(memory_semantic, "_request", embed)
    monkeypatch.setattr(memory_semantic, "TIMEOUT", 0.01)
    calls = []
    async with agent(calls, options(8021)) as (c, svc):
        for text in (STYLE, NEAR, FAR):
            await add(c, text)
        await run(c, svc, QUESTION)
        assert submitted(calls[-1]) == [STYLE]
        assert len(await cache(svc)) == (2 if error in {"ambiguous", "weak"} else 0)


async def duplicate(c):
    return await add(c, NEAR), await add(c, NEAR)


async def test_review_manual_priority_four_relationships_and_no_automatic_mutation(monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "1")
    calls = []
    async with agent(calls, options(8011, memory_vectors=False, share_preferences=False)) as (c, svc):
        p = await owner(svc)
        await run(c, svc, OLDER)
        [(mid, origin)] = (await svc.store.scan(p.owner, memory_sources.ORIGINS)).items()
        assert not origin["explicit"]
        await add(c, NEWER)
        await add(c, "我喜欢用英语回答")
        await add(c, NEWER)
        assert not any(i["action"] == "STALE" for i in await reviews.generate(svc, p))
        origin["observed"] = (datetime.now(UTC) - timedelta(days=181)).isoformat()
        await svc.store.put(p.owner, memory_sources.ORIGINS, mid, origin)
        before = await svc.store.scan(p.owner, "memory")
        pending = await reviews.generate(svc, p)
        assert {v["action"] for v in pending} == {"DUPLICATE", "CONFLICT", "STALE", "MERGE"}
        assert len(pending) == 4 and all(v["status"] == "PENDING_REVIEW" for v in pending)
        assert pending == await reviews.generate(svc, p) == await reviews.list_reviews(svc, p)
        conflict = next(v for v in pending if v["action"] == "CONFLICT")
        assert [v["origin"] for v in conflict["items"]] == ["MANUAL", "AUTO"]
        for item, decision, expected in zip(
            pending[:2], ["CONFIRM", "REJECT"], ["CONFIRMED", "REJECTED"], strict=True
        ):
            receipt = await reviews.review(svc, p, item["id"], decision)
            assert receipt["status"] == expected
            assert receipt == await reviews.review(svc, p, item["id"], decision)
        with pytest.raises(AgentError, match="MEMORY_VERSION_CONFLICT"):
            await reviews.review(svc, p, pending[0]["id"], "REJECT")
        latest = await reviews.generate(svc, p)
        assert [v["status"] for v in latest][:2] == ["CONFIRMED", "REJECTED"]
        assert before == await svc.store.scan(p.owner, "memory")
        assert len(calls) == 1 and OLDER not in str(latest) and NEWER not in str(latest)
        await reset(c)
        assert not await reviews.list_reviews(svc, p)
        assert not await svc.store.scan(p.owner, reviews.REVIEWS)
        for item in pending:
            with pytest.raises(AgentError, match="MEMORY_NOT_FOUND"):
                await reviews.review(svc, p, item["id"], "CONFIRM")


async def test_reviews_require_opt_in_active_owner_and_matching_scope():
    async with agent([], Settings()) as (c, svc):
        p = await owner(svc)
        with pytest.raises(AgentError, match="NOT_FOUND"):
            await reviews.generate(svc, p)
        svc.settings = svc.ledger.settings = replace(svc.settings, memory_consolidation=True)
        await duplicate(c)
        await add(c, NEAR, "VIDEO", "1001")
        await add(c, NEAR, "VIDEO", "1001")
        [proposal] = await reviews.generate(svc, p)
        other = await svc.bridge.principal("other")
        assert not await reviews.generate(svc, other) and not await reviews.list_reviews(svc, other)
        with pytest.raises(AgentError, match="FORBIDDEN"):
            await reviews.list_reviews(svc, replace(p, token=other.token))
        with pytest.raises(AgentError, match="MEMORY_NOT_FOUND"):
            await reviews.review(svc, other, proposal["id"], "CONFIRM")
        with pytest.raises(AgentError, match="INVALID_REQUEST"):
            await reviews.review(svc, p, proposal["id"], "APPLY")
        for version, value in enumerate(("OFF", "ON")):
            (
                await c.patch("memory-settings", json=dict(mode=value, expectedVersion=version))
            ).raise_for_status()
            if not version:
                with pytest.raises(AgentError, match="MEMORY_DISABLED"):
                    await reviews.list_reviews(svc, p)
        [replacement] = await reviews.generate(svc, p)
        assert replacement["id"] != proposal["id"]


@pytest.mark.parametrize("action", ["delete", "update", "expire", "source"])
async def test_pending_proposals_are_revalidated_before_decision(action):
    async with agent([], Settings(memory_consolidation=True)) as (c, svc):
        p = await owner(svc)
        if action == "source":
            path = await run(c, svc, "请记住我的偏好：" + NEAR)
            sid = (await c.get(path)).json()["sessionId"]
            await add(c, NEAR)
        else:
            mid, _ = await duplicate(c)
        [proposal] = await reviews.generate(svc, p)
        if action == "expire":
            item = await svc.store.get(p.owner, "memory", mid)
            item["content"]["expiresAt"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
            await svc.store.put(p.owner, "memory", mid, item)
        elif action == "source":
            (await c.delete("sessions/" + sid)).raise_for_status()
        else:
            await change(c, mid, action)
        assert not await reviews.list_reviews(svc, p)
        with pytest.raises(AgentError, match="MEMORY_NOT_FOUND"):
            await reviews.review(svc, p, proposal["id"], "CONFIRM")
        assert not await reviews.generate(svc, p)
        assert not await svc.store.scan(p.owner, reviews.REVIEWS)


async def test_interrupted_review_batch_rolls_back_restarts_and_retains_decision(
    persistent_database, monkeypatch
):
    cfg = Settings(memory_consolidation=True, database=persistent_database)
    original = Tx.put

    async def interrupted(tx, owner, ns, key, value):
        await original(tx, owner, ns, key, value)
        if ns == reviews.REVIEWS:
            raise asyncio.CancelledError

    async with agent([], cfg) as (c, svc):
        p = await owner(svc)
        await duplicate(c)
        await add(c, NEAR)
        with monkeypatch.context() as patch:
            patch.setattr(Tx, "put", interrupted)
            with pytest.raises(asyncio.CancelledError):
                await reviews.generate(svc, p)
        assert not await svc.store.scan(p.owner, reviews.REVIEWS)
    async with agent([], cfg) as (_, svc):
        p = await owner(svc)
        a, b = await asyncio.gather(reviews.generate(svc, p), reviews.generate(svc, p))
        assert len(a) == 2 and a == b
        await reviews.review(svc, p, a[0]["id"], "REJECT")
    async with agent([], cfg) as (c, svc):
        p = await owner(svc)
        latest = await reviews.generate(svc, p)
        assert [r["status"] for r in latest] == ["REJECTED", "PENDING_REVIEW"]
        await reset(c)
        assert not await svc.store.scan(p.owner, reviews.REVIEWS)


async def test_failed_owner_edit_rolls_back_all_derived_invalidations(monkeypatch):
    async with peer() as (port, _, _, _), agent([], options(port)) as (c, svc):
        p = await owner(svc)
        _, mid = await duplicate(c)
        await run(c, svc, QUESTION)
        vectors = await cache(svc)
        [proposal] = await reviews.generate(svc, p)
        assert len(vectors) == 1 and await svc.store.get(p.owner, memory_vectors.CURRENT, mid)
        original = Tx.put

        async def interrupt(tx, owner, ns, key, value):
            if ns == "memory" and key == mid:
                raise RuntimeError("interrupted edit")
            await original(tx, owner, ns, key, value)

        monkeypatch.setattr(Tx, "put", interrupt)
        with pytest.raises(RuntimeError, match="interrupted edit"):
            await change(c, mid, "update")
        assert await cache(svc) == vectors and await reviews.list_reviews(svc, p) == [proposal]
        assert (await svc.store.get(p.owner, "memory", mid))["version"] == 1


def test_mysql_json_does_not_round_trip_vector_components_as_numbers():
    # A real MySQL 8.0 JSON column rounded these unit-vector components by a last-place bit.
    item = {"content": {"text": NEAR}}
    values = [0.9922778767136677, 0.12403473458920847, 0.0]
    record = json.loads(json.dumps(memory_vectors._record("key", item, values)))
    assert isinstance(record["vector"], str)
    assert memory_vectors._cached(record, "key", item, 3) == values
    assert memory_vectors._cached(record, "wrong-key", item, 3) is None
    assert memory_vectors._cached(record, "key", {"content": {"text": FAR}}, 3) is None
    assert memory_vectors._cached(record, "key", item, 2) is None


async def test_expired_vector_and_cache_during_readonly_are_never_used():
    calls = []
    async with peer() as (port, sent, _, _), agent(calls, options(port)) as (c, svc):
        p = await owner(svc)
        mid = await add(c, NEAR)
        await run(c, svc, QUESTION)
        assert len(await cache(svc)) == 1 and len(sent) == 1
        item = await svc.store.get(p.owner, "memory", mid)
        item["content"]["expiresAt"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
        await svc.store.put(p.owner, "memory", mid, item)
        path = await run(c, svc, QUESTION)
        assert not (await c.get(path + "/memory")).json()["items"] and len(sent) == 1
        await add(c, NEAR)
        (
            await c.patch("memory-settings", json={"mode": "READ_ONLY", "expectedVersion": 0})
        ).raise_for_status()
        path = await run(c, svc, QUESTION)
        assert not (await c.get(path + "/memory")).json()["items"] and len(sent) == 1
        assert not await cache(svc)


async def test_optional_topic_must_match_same_candidate_on_warm_cache(monkeypatch):
    seen = []

    async def embed(_, body):
        batch = json.loads(body)["input"]
        seen.append(batch)
        # Topic agrees with query on the first call only.
        near, far = [1, 0, 0], [0, 1, 0]
        return reply([near, near, far, near] if len(seen) == 1 else [near, far])

    monkeypatch.setattr(memory_semantic, "_request", embed)
    calls = []
    async with agent(calls, options(8123, memory_embedding_verify_topic=True)) as (c, svc):
        await add(c, NEAR)
        await add(c, FAR)
        await run(c, svc, QUESTION)
        assert submitted(calls[-1]) == [NEAR]
        path = await run(c, svc, QUESTION)
        assert len(seen[0]) == 4 and seen[1] == seen[0][:2]
        assert not (await c.get(path + "/memory")).json()["items"]


async def test_frozen_v9_negatives_do_not_send_capability_questions_or_candidates():
    source = Path(__file__).resolve().parents[1] / "scripts" / "fixtures" / "recall_blind_v9.json"
    fixture = json.loads(source.read_bytes())
    items = [
        dict(
            id=key,
            sequence=i,
            content=dict(kind="PREFERENCE", scope=dict(type="USER", key="self"), text=text),
        )
        for i, (key, text) in enumerate(fixture["preferences"].items())
    ]

    class Block:
        async def match(self, *args, **kwargs):
            pytest.fail("a negative case attempted to embed user data")

    negatives = [text for text, expected in fixture["probes"] if expected is None]
    assert len(negatives) == 16
    for text in negatives:
        assert not await memory_recall.for_chat(text, None, [], items, options(8123), index=Block())
