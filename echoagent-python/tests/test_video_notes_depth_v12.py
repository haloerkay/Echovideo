"""Process-local video sharing, private notes receipts and explicit charged retries."""

import asyncio
import hashlib
import os
import secrets
import subprocess
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock

import pytest

from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service
from echoagent.video import analyze
from echoagent.video.bridge import digest, now, video
from echoagent.video.notes import BUDGET, RESERVATION, NotesWorker, find, handle, retry, verify_document
from echoagent.video.notes_objects import MAX_BYTES, NotesObjectIO
from echoagent.video.workers import stop_workers


@pytest.fixture
async def env(tmp_path, request):
    options = getattr(request, "param", {})
    settings = Settings(
        artifact_dir=str(tmp_path / "private") if options.get("objects", True) else "",
        storage_normalized=options.get("normalized", False),
        worker_leases=options.get("leases", False),
    )
    svc = Service(settings)
    await svc.start()
    await stop_workers(svc)
    try:
        yield svc, video(svc), await svc.bridge.principal("demo")
    finally:
        await svc.close()


async def wait_for_readers(v, count):
    async with asyncio.timeout(3):
        while sum(v.flight_readers.values()) != count:
            await asyncio.sleep(0.001)


@pytest.mark.parametrize("cancel", [0, 1, 6])
async def test_waiter_cancellation_does_not_abort_flight_or_share_mutable_data(env, monkeypatch, cancel):
    svc, v, p = env
    gate = asyncio.Event()
    sample = v.sample

    async def delayed(*args):
        await gate.wait()
        return await sample(*args)

    mock = AsyncMock(side_effect=delayed)
    monkeypatch.setattr(v, "sample", mock)
    tasks = [asyncio.create_task(analyze(svc, p, 1001, 0, 12000)) for _ in range(7)]
    try:
        await wait_for_readers(v, 7)
        assert len(v.flights) == 1
        tasks[cancel].cancel()
        await wait_for_readers(v, 6)
    finally:
        gate.set()
        results = await asyncio.gather(*tasks, return_exceptions=True)
    assert isinstance(results.pop(cancel), asyncio.CancelledError)
    assert mock.await_count == 1 and not v.flights and not v.flight_readers
    assert all(result == results[0] for result in results)
    first = results[0]
    first["moments"].clear()
    assert results[1]["moments"]
    assert await analyze(svc, p, 1001, 0, 12000) == results[1]
    assert mock.await_count == 1


@pytest.mark.parametrize(
    "isolation", ["tenant", "user", "video", "version", "window", "screen", "model", "parallel", "refresh"]
)
async def test_separate_material_never_joins_blocked_flight(env, monkeypatch, isolation):
    svc, v, actor = env
    source, sample = v.source, v.sample
    start, release = asyncio.Event(), asyncio.Event()

    async def delayed(*args):
        if not start.is_set():
            start.set()
            await release.wait()
        return await sample(*args)

    blocked = AsyncMock(side_effect=delayed)
    monkeypatch.setattr(v, "sample", blocked)
    leader = asyncio.create_task(analyze(svc, actor, "1001", 0, 2000))
    try:
        await asyncio.wait_for(start.wait(), 3)
        reader, vid, end = actor, "1001", 2000
        if isolation == "tenant":
            reader = replace(actor, tenant="other-site")

            # Both isolated test tenants own the same physical asset. Demo
            # credentials are ordinarily rejected outside the demo tenant.
            async def both_sites(user, target):
                assert user in (actor, reader)
                return await source(actor, target)

            monkeypatch.setattr(v, "source", both_sites)
        if isolation == "user":
            reader = await svc.bridge.principal("other")
        if isolation == "video":
            vid = "2001"
        if isolation == "window":
            end = 1500
        if isolation == "model":
            monkeypatch.setattr(v, "model", "replacement")
        if isolation == "parallel":
            monkeypatch.setattr(v, "parallel", not v.parallel)
        if isolation == "version":

            async def replaced(*args):
                return {**await source(*args), "sourceVersion": "c" * 64}

            monkeypatch.setattr(v, "source", replaced)
        second = await asyncio.wait_for(
            analyze(svc, reader, vid, 0, end, screen=isolation == "screen", refresh=isolation == "refresh"), 3
        )
        if isolation == "refresh":
            assert await analyze(svc, reader, vid, 0, end) == second
        if isolation == "screen":
            assert not second["transcript"] and not second["transcriptSegments"]
            assert await analyze(svc, actor, vid, 0, end, screen=True) == second
        assert blocked.await_count == 2
    finally:
        release.set()
        [first] = await asyncio.gather(leader, return_exceptions=True)
    if isolation == "version":
        assert isinstance(first, AgentError) and first.code == "VIDEO_VERSION_CHANGED" and first.status == 409
    elif isolation in ("model", "parallel"):
        assert isinstance(first, AgentError) and first.code == "MODEL_REVISION_UNAVAILABLE"
        assert first.status == 409
    elif isolation == "screen":
        assert first["transcript"] and await analyze(svc, actor, "1001", 0, 2000) == first
    elif isolation == "refresh":
        assert await analyze(svc, actor, "1001", 0, 2000) == second
    else:
        assert isinstance(first, dict)
    assert not v.flights and not v.flight_readers


async def test_full_flights_accept_same_key_and_reject_new_key_with_existing_429(env, monkeypatch):
    svc, v, p = env
    monkeypatch.setattr(v.analysis_flights, "capacity", 1)
    gate = asyncio.Event()
    original = v.sample

    async def delayed(*args):
        await gate.wait()
        return await original(*args)

    mock = AsyncMock(side_effect=delayed)
    monkeypatch.setattr(v, "sample", mock)
    tasks = [asyncio.create_task(analyze(svc, p, 1001, 0, 2000)) for _ in range(2)]
    try:
        await wait_for_readers(v, 2)
        with pytest.raises(AgentError) as failure:
            await analyze(svc, p, 1001, 0, 3000)
        assert failure.value.code == "CAPACITY_EXCEEDED" and failure.value.status == 429
    finally:
        gate.set()
        first, second = await asyncio.gather(*tasks)
    assert first == second and mock.await_count == 1
    assert await analyze(svc, p, 1001, 0, 3000)
    assert mock.await_count == 2


async def test_just_finished_cache_is_rechecked_after_election(env, monkeypatch):
    svc, v, p = env
    facts = await analyze(svc, p, 1001, 0, 2000)
    get = svc.store.get
    misses = 0

    async def stale(*key):
        nonlocal misses
        if key[1] == "video_cache" and not misses:
            misses += 1
            return None
        return await get(*key)

    monkeypatch.setattr(svc.store, "get", stale)
    sample = AsyncMock(side_effect=AssertionError("unexpected media dispatch"))
    monkeypatch.setattr(v, "sample", sample)
    assert await analyze(svc, p, 1001, 0, 2000) == facts
    assert misses == 1
    sample.assert_not_awaited()


async def fresh(env):
    _, v, p = env
    identity = await v.identity(p, "1001")
    return await find(v, p, identity, None, True, "first")


async def produce(env, job=None):
    svc, v, p = env
    worker = NotesWorker(v, p.owner, job or await fresh(env))
    await worker.run()
    return await svc.store.get(*worker.key)


async def document(env, job):
    _, v, p = env
    return await handle(v, p, "1001", job["id"], "document", None, None)


async def pointer(env, job):
    svc, _, p = env
    return await svc.store.get(p.owner, "notes_document", job["id"])


@pytest.mark.parametrize("env", [{"objects": False}, {}, {"normalized": True, "leases": True}], indirect=True)
async def test_private_material_and_document_or_compatible_inline_sql(env):
    svc, _, p = env
    job = await produce(env)
    assert job["status"] == "READY"
    receipts = await svc.store.scan(p.owner, "notes_receipt")
    assert set(receipts) == {entry.get("receiptRef", entry["digest"]) for entry in job["calls"].values()}
    row, doc = await pointer(env, job), await document(env, job)
    assert digest(doc) == job["documentDigest"] and len(doc["coverage"]["units"]) == 3
    if svc.vault.backend:
        assert job["documentRef"] == digest(row)
        for item in [row, *receipts.values()]:
            assert item.keys() == {"_private"}
            ref = item["_private"]
            data = (Path(svc.settings.artifact_dir) / ref["key"]).read_bytes()
            assert len(data) == ref["bytes"] <= MAX_BYTES
        assert not await svc.store.scan("_", "object_gc")
        assert len(list(Path(svc.settings.artifact_dir).iterdir())) == 1 + len(receipts)
    else:
        assert row == doc and all("_private" not in step for step in receipts.values())


@pytest.mark.parametrize("corruption", ["bytes", "length", "sha", "swapped", "generation", "scope"])
async def test_published_document_integrity_and_owner_binding(env, corruption):
    svc, _, p = env
    job = await produce(env)
    row = await pointer(env, job)
    ref = row["_private"]
    if corruption == "bytes":
        path = Path(svc.settings.artifact_dir) / ref["key"]
        original = path.read_bytes()
        path.write_bytes(b"!" + original[1:])
    elif corruption == "length":
        ref["bytes"] -= 1
    elif corruption == "sha":
        ref["sha"] = "0" * 64
    elif corruption == "swapped":
        key = job["calls"]["summary"]["receiptRef"]
        row = await svc.store.get(p.owner, "notes_receipt", key)
    elif corruption == "generation":
        job["generation"] += 1
    else:
        with pytest.raises(AgentError, match="CONTENT_RESULT_UNAVAILABLE"):
            await NotesObjectIO(svc, "different-owner", job).read(
                "document", row, digest(row), quality=job["quality"]
            )
        return
    job["documentRef"] = digest(row)
    await svc.store.put(p.owner, "notes_document", job["id"], row)
    await svc.store.put(p.owner, "notes_job", job["id"], job)
    with pytest.raises(AgentError, match="CONTENT_RESULT_UNAVAILABLE"):
        await document(env, job)


@pytest.mark.parametrize("change", ["sourceVersion", "revocationEpoch", "revoked"])
async def test_recheck_after_object_download(env, monkeypatch, change):
    _, v, p = env
    job = await produce(env)
    current = deepcopy(job["identity"])
    current["asset"][change] = 2 if change == "revocationEpoch" else "f" * 64
    second = AgentError("FORBIDDEN", 403) if change == "revoked" else current
    reads = AsyncMock(side_effect=[job["identity"], second])
    monkeypatch.setattr(v, "identity", reads)
    with pytest.raises(AgentError) as failure:
        await document(env, job)
    assert failure.value.status == (403 if change == "revoked" else 409)
    assert reads.await_count == 2


@pytest.mark.parametrize("change", ["gap", "outside", "citation", "hash", "plan"])
async def test_read_rechecks_coverage_even_for_matching_document_digest(env, change):
    job = await produce(env)
    doc = await document(env, job)
    unit = doc["coverage"]["units"][0]
    if change == "gap":
        doc["coverage"]["units"].pop()
    elif change == "outside":
        unit["sampledAtMs"] = [unit["dependency"]["endMs"]]
    elif change == "citation":
        doc["sections"][0]["blocks"][0]["citations"][0]["range"]["startMs"] += 1
    elif change == "hash":
        unit["audioDigest"] = "0" * 64
    else:
        job["planDigest"] = "a" * 64
    with pytest.raises(AgentError, match="NOTES_SOURCE_CONFLICT"):
        verify_document(job, doc)


async def test_lost_put_response_reconciles_without_duplicate_upload(env, monkeypatch):
    svc, _, _ = env
    backend = svc.vault.backend
    original = backend.put
    writes = []

    def lost(key, data):
        writes.append(key)
        original(key, data)
        raise OSError("acknowledgment lost")

    monkeypatch.setattr(backend, "put", lost)
    job = await produce(env)
    assert job["status"] == "READY" and await document(env, job)
    assert len(set(writes)) == len(writes) == len(job["calls"]) + 1


async def test_tampered_receipt_blocks_publication_and_orphan_is_collectable(env, monkeypatch):
    svc, _, p = env
    original = NotesWorker.summarize

    async def corrupt(self, template):
        result = await original(self, template)
        ref = self.job["calls"]["audio:u-0"]["receiptRef"]
        row = await svc.store.get(p.owner, "notes_receipt", ref)
        (Path(svc.settings.artifact_dir) / row["_private"]["key"]).write_bytes(b"corrupt")
        return result

    monkeypatch.setattr(NotesWorker, "summarize", corrupt)
    job = await produce(env)
    assert job["status"] == "FAILED" and job["error"] == "CONTENT_RESULT_UNAVAILABLE"
    assert not await pointer(env, job)
    [abandoned] = (await svc.store.scan("_", "object_gc")).keys()
    await svc.store.put("_", "object_gc", abandoned, {"after": now().isoformat()})
    await svc.vault.sweep()
    assert not (Path(svc.settings.artifact_dir) / abandoned).exists()


async def test_oversize_object_never_uploaded(env):
    svc, _, p = env
    job = await fresh(env)
    with pytest.raises(AgentError, match="NOTES_DOCUMENT_TOO_LARGE"):
        await NotesObjectIO(svc, p.owner, job).stage("summary", {"data": "x" * MAX_BYTES})
    assert not await svc.store.scan("_", "object_gc")


async def failed(env, *, quality=False, attempts=1):
    svc, _, p = env
    job = await fresh(env)
    name = "summary" if quality else "audio:u-0"
    job.update(
        status="PARTIAL",
        error="NOTES_QUALITY_REJECTED" if quality else "NOTES_CALL_UNKNOWN",
        calls={name: dict(state="REJECTED" if quality else "UNKNOWN", attempts=attempts, grantId="old")},
        reserved=0 if quality else RESERVATION,
        used=RESERVATION * 2,
    )
    await svc.store.put(p.owner, "notes_job", job["id"], job)
    return job


@pytest.mark.parametrize("quality", [True, False])
@pytest.mark.parametrize("attempts", [-1, 0, 1, 2, 3, 4, 5, True])
async def test_retry_attempts_and_preexisting_balance(env, monkeypatch, quality, attempts):
    svc, v, p = env
    job = await failed(env, quality=quality, attempts=attempts)
    grant = AsyncMock(wraps=v.grant)
    monkeypatch.setattr(v, "grant", grant)
    if type(attempts) is not int or attempts < 1 or attempts >= (4 if quality else 3):
        with pytest.raises(AgentError, match="NOTES_RETRY_UNAVAILABLE"):
            await retry(v, p.owner, job)
        grant.assert_not_awaited()
        assert await svc.store.get(p.owner, "notes_job", job["id"]) == job
        return
    updated = await retry(v, p.owner, job)
    grant.assert_awaited_once()
    assert updated["generation"] == 2 and updated["status"] == "QUEUED"
    assert updated["reserved"] == 0 and updated["used"] == job["used"] + job["reserved"]
    [history] = updated["retryHistory"]
    assert history["charged"] == job["reserved"] and history["attempts"] == attempts
    assert history["state"] == ("REJECTED_RETRY" if quality else "UNKNOWN_CHARGED")
    assert updated["retryGrant"]["grant"]["id"] != "old"


@pytest.mark.parametrize(
    "mode",
    [
        "running",
        "empty",
        "multiple",
        "mismatch",
        "budget",
        "expired",
        "dispatch",
        "negative",
        "short",
        "revision",
        "unrelated",
        "invalid_unit",
    ],
)
async def test_invalid_retry_cannot_issue_grant_or_change_ledger(env, monkeypatch, mode):
    svc, v, p = env
    job = await failed(env)
    if mode == "running":
        job["status"] = "RUNNING"
    elif mode == "empty":
        job["calls"].clear()
    elif mode == "multiple":
        job["calls"]["summary"] = {"state": "REJECTED", "attempts": 1}
    elif mode == "mismatch":
        job["calls"]["audio:u-0"]["state"] = "REJECTED"
    elif mode == "budget":
        job["used"] = BUDGET - 2 * RESERVATION + 1
    elif mode == "expired":
        job["deadline"] = (now() - timedelta(seconds=1)).isoformat()
    elif mode == "dispatch":
        job["calls"]["visual:u-0"] = {"state": "DISPATCHING", "attempts": 1}
    elif mode == "negative":
        job["used"] = -1
    elif mode == "short":
        job["reserved"] -= 1
    elif mode == "revision":
        job["policy"] = "wrong"
    elif mode == "unrelated":
        job["error"] = "FORBIDDEN"
    elif mode == "invalid_unit":
        job["calls"]["audio:u-999"] = job["calls"].pop("audio:u-0")
    await svc.store.put(p.owner, "notes_job", job["id"], job)
    grant = AsyncMock(side_effect=AssertionError("unexpected service authority call"))
    monkeypatch.setattr(v, "grant", grant)
    with pytest.raises(AgentError, match="NOTES_RETRY_UNAVAILABLE"):
        await retry(v, p.owner, job)
    grant.assert_not_awaited()
    assert await svc.store.get(p.owner, "notes_job", job["id"]) == job


@pytest.mark.parametrize("cause", ["expired", "revoked", "asset", "old"])
async def test_invalid_retry_grant_is_never_queued_or_charged(env, monkeypatch, cause):
    svc, v, p = env
    job = await failed(env)
    grant = await v.grant(job["identity"], context=job["context"])
    expected = "FORBIDDEN"
    if cause == "revoked":
        monkeypatch.setattr(v, "checkpoint", AsyncMock(side_effect=AgentError("FORBIDDEN", 403)))
    elif cause == "expired":
        grant["expiresAt"] = (now() - timedelta(seconds=1)).isoformat()
    elif cause == "asset":
        grant["asset"] = {**grant["asset"], "sourceVersion": "f" * 64}
        expected = "VIDEO_VERSION_CHANGED"
    else:
        grant["id"] = "old"
        expected = "NOTES_RETRY_UNAVAILABLE"
    monkeypatch.setattr(v, "grant", AsyncMock(return_value=grant))
    with pytest.raises(AgentError, match=expected):
        await retry(v, p.owner, job)
    assert await svc.store.get(p.owner, "notes_job", job["id"]) == job


@pytest.mark.parametrize("env", [{}, {"leases": True, "normalized": True}], indirect=True)
async def test_unknown_partial_requires_explicit_retry_and_concurrent_clicks_charge_once(env):
    svc, v, p = env
    worker = NotesWorker(v, p.owner, await fresh(env))
    await worker.save(
        status="RUNNING",
        leaseUntil=(now() - timedelta(seconds=1)).isoformat(),
        calls={"audio:u-0": dict(state="DISPATCHING", attempts=1, grantId="old")},
        reserved=RESERVATION,
    )
    await worker.run()
    partial = await svc.store.get(*worker.key)
    assert partial["status"] == "PARTIAL" and partial["reserved"] == RESERVATION
    assert partial["error"] == ("OPERATION_RESULT_UNKNOWN" if svc.leases.enabled else "NOTES_CALL_UNKNOWN")
    await produce(env, partial)
    assert await svc.store.get(*worker.key) == partial
    replies = await asyncio.gather(*(retry(v, p.owner, partial) for _ in range(2)), return_exceptions=True)
    [winner] = [reply for reply in replies if isinstance(reply, dict)]
    [loser] = [reply for reply in replies if isinstance(reply, AgentError)]
    assert loser.code == "NOTES_RETRY_UNAVAILABLE" and winner["status"] == "QUEUED"
    assert winner["calls"]["audio:u-0"]["state"] == "UNKNOWN_CHARGED"
    assert winner["used"] == RESERVATION and winner["reserved"] == 0
    completed = await produce(env, winner)
    assert completed["status"] == "READY" and await document(env, completed)
    assert completed["calls"]["audio:u-0"]["attempts"] == 2
    assert completed["retryHistory"] == winner["retryHistory"]
    assert completed["used"] == RESERVATION * (len(completed["calls"]) + 1)
    assert completed["reserved"] == 0


async def test_quality_retry_keeps_verified_sources_and_collects_rejected_material(env, monkeypatch):
    svc, v, p = env

    async def rejected(self, doc):
        async def bad(_):
            return {"passed": False}

        return await self.call("summary", None, bad)

    with monkeypatch.context() as patch:
        patch.setattr(NotesWorker, "summarize", rejected)
        prior = await produce(env)
    assert prior["status"] == "PARTIAL"
    old_ref = prior["calls"]["summary"]["receiptRef"]
    row = await svc.store.get(p.owner, "notes_receipt", old_ref)
    key = row["_private"]["key"]
    updated = await retry(v, p.owner, prior)
    assert updated["used"] == prior["used"]
    assert await svc.store.get(p.owner, "notes_receipt", old_ref) is None
    await svc.vault.sweep()
    assert not (Path(svc.settings.artifact_dir) / key).exists()
    no_media = AsyncMock(side_effect=AssertionError("committed material should not be regenerated"))
    monkeypatch.setattr(v, "processing_media", no_media)
    completed = await produce(env, updated)
    no_media.assert_not_awaited()
    assert completed["status"] == "READY" and completed["calls"]["summary"]["attempts"] == 2
    assert await document(env, completed)
    assert completed["used"] == prior["used"] + 2 * RESERVATION
    assert completed["calls"]["audio:u-0"] == prior["calls"]["audio:u-0"]


async def test_damaged_document_after_upload_never_becomes_visible(env, monkeypatch):
    svc, _, _ = env
    original = NotesObjectIO.stage

    async def damaged(self, name, content, **kwargs):
        row = await original(self, name, content, **kwargs)
        if name == "document":
            path = Path(svc.settings.artifact_dir) / row["_private"]["key"]
            path.write_bytes(b"!" + path.read_bytes()[1:])
        return row

    monkeypatch.setattr(NotesObjectIO, "stage", damaged)
    job = await produce(env)
    assert job["status"] == "FAILED" and job["error"] == "CONTENT_RESULT_UNAVAILABLE"
    assert not await pointer(env, job)


async def test_missing_document_reference_during_download_is_rejected(env, monkeypatch):
    svc, v, p = env
    job = await produce(env)
    identity, count = v.identity, 0

    async def removed(*args):
        nonlocal count
        count += 1
        if count == 2:
            await svc.store.delete(p.owner, "notes_document", job["id"])
        return await identity(*args)

    monkeypatch.setattr(v, "identity", removed)
    with pytest.raises(AgentError, match="NOTES_SOURCE_CONFLICT"):
        await document(env, job)


@pytest.mark.parametrize("state", ["UNKNOWN", "REJECTED", "DISPATCHING"])
async def test_failed_dependency_cannot_redispatch_without_retry_admission(env, state):
    _, v, p = env
    job = await fresh(env)
    job["calls"] = {"summary": {"state": state, "attempts": 1}}
    worker = NotesWorker(v, p.owner, job)
    model = AsyncMock()
    with pytest.raises(AgentError, match="NOTES_RETRY_UNAVAILABLE"):
        await worker.call("summary", None, model)
    model.assert_not_awaited()


if os.environ.get("ECHO_TEST_NOTES_MINIO_SERVER"):

    @pytest.fixture
    def private_bucket(monkeypatch):
        """A fresh loopback-only MinIO process, never an existing bucket."""
        monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
        from minio import Minio
        from sessioncheck import check, media_probe

        binary = Path(os.environ["ECHO_TEST_NOTES_MINIO_SERVER"]).resolve(strict=True)
        endpoint = f"127.0.0.1:{check.unused_port()}"
        user, password = secrets.token_hex(8), secrets.token_hex(24)
        bucket = "notes-" + secrets.token_hex(8)
        with TemporaryDirectory(prefix="private-notes-") as folder:
            work = Path(folder)
            data = work / "data"
            data.mkdir()
            env = {
                k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "PATH", "LANG", "LC_ALL"}
            }
            env.update(
                HOME=folder,
                TMPDIR=folder,
                MINIO_ROOT_USER=user,
                MINIO_ROOT_PASSWORD=password,
                MINIO_BROWSER="off",
                MINIO_UPDATE="off",
            )
            proc = subprocess.Popen(
                [binary, "server", "--quiet", "--address", endpoint, data],
                env=env,
                cwd=work,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                client = Minio(endpoint, user, password, secure=False)
                media_probe.wait_for_storage(proc, data, client)
                client.make_bucket(bucket)
                monkeypatch.setenv("ECHO_S3_ACCESS_KEY", user)
                monkeypatch.setenv("ECHO_S3_SECRET_KEY", password)
                monkeypatch.setenv("ECHO_S3_URL", "http://" + endpoint)
                yield work, bucket, client
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
        assert proc.poll() is not None and not work.exists()

    async def test_private_minio_reopen_and_reject_tampered_receipt_and_document(private_bucket):
        work, bucket, client = private_bucket
        settings = Settings(
            database="sqlite+aiosqlite:///" + (work / "isolation.db").as_posix(),
            s3_bucket=bucket,
            storage_normalized=True,
            worker_leases=True,
        )
        svc = Service(settings)
        await svc.start()
        try:
            await stop_workers(svc)
            p = await svc.bridge.principal("demo")
            env = svc, video(svc), p
            job = await produce(env)
            assert job["status"] == "READY"
            doc = await document(env, job)
            assert len(doc["coverage"]["units"]) == 3 and digest(doc) == job["documentDigest"]
            rows = await svc.store.scan(p.owner, "notes_receipt")
            entry = await pointer(env, job)
            keys = {
                item.object_name
                for item in client.list_objects(bucket, prefix="echoagent/v2/", recursive=True)
            }
            assert len(rows) == 8 and len(keys) == 9
            for row in [*rows.values(), entry]:
                assert row.keys() == {"_private"}
                ref = row["_private"]
                keys.remove("echoagent/v2/" + ref["key"])
                raw = svc.vault.backend.get(ref["key"])
                assert ref["bytes"] == len(raw) and ref["sha"] == hashlib.sha256(raw).hexdigest()
            assert not keys and not await svc.store.scan("_", "object_gc")
        finally:
            await svc.close()

        svc = Service(settings)
        await svc.start()
        try:
            await stop_workers(svc)
            v = video(svc)
            env = svc, v, await svc.bridge.principal("demo")
            assert await document(env, job) == doc
            worker = NotesWorker(v, p.owner, job)
            call = job["calls"]["audio:u-0"]
            for row in (rows[call["receiptRef"]], entry):
                key = row["_private"]["key"]
                raw = svc.vault.backend.get(key)
                svc.vault.backend.put(key, b"!" + raw[1:])
                with pytest.raises(AgentError, match="CONTENT_RESULT_UNAVAILABLE") as failure:
                    if row is entry:
                        await document(env, job)
                    else:
                        await worker.receipt("audio:u-0", call)
                assert failure.value.status == 503
        finally:
            await svc.close()
