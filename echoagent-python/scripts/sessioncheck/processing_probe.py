"""Exercise public media grants through the Python service adapter, never using a viewer JWT as authority."""

import secrets
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx

from echoagent.business import Business
from echoagent.contracts import AgentError
from echoagent.video.bridge import Video

MIGRATION = (
    Path(__file__).resolve().parents[3]
    / "EchoVideo/deploy/site/migrations/20261115_content_processing_authority.sql"
)


async def verify_processing(work, url, sql, owner, token, version):
    sql(MIGRATION.read_text(encoding="utf-8"))
    auth_file = work / "service-token"
    auth_file.write_text(token, encoding="ascii")
    auth_file.chmod(0o600)
    revocations = []

    async def record(response):
        if response.request.url.path.endswith("/revoke"):
            revocations.append(response.status_code)

    async with httpx.AsyncClient(trust_env=False, timeout=60, event_hooks={"response": [record]}) as client:
        bridge = Business(url, client)
        adapter = Video(SimpleNamespace(bridge=bridge, client=client))
        adapter.token_file = str(auth_file)
        user = await bridge.principal(owner["Authorization"].split()[1])
        identity = await adapter.identity(user, "1004")
        assert identity["asset"]["sourceVersion"] == version
        request = str(uuid4())
        grant = await adapter.grant(identity, request_id=request)
        assert await adapter.grant(identity, request_id=request) == grant
        await adapter.checkpoint(grant, "ADMISSION")
        media = await adapter.processing_media(grant, 4000, 1000, 3000, False)
        assert [frame["atMs"] for frame in media["frames"]] == [1500, 2500]
        assert media["source"]["sourceVersion"] == version and not media["audioBase64"]
        try:
            await adapter.processing_media(grant, 4000, 1000, 3000, True)
        except AgentError as exc:
            assert exc.code == "CONTENT_MEDIA_UNSUPPORTED"
        else:
            raise AssertionError("Silent input accepted as an audio clip")
        revoke = f"{bridge.base_url}/content-processing/grants/{request}/revoke"
        for headers in ({}, owner, {"X-Content-Processing-Token": secrets.token_hex(32)}):
            response = await client.post(revoke, headers=headers, json={})
            assert response.status_code == 401
        await adapter.checkpoint(grant, "COMMIT")
        alternate = await adapter.grant(identity)
        # A withdrawn public video is no longer processable even if the original owner can watch it.
        sql("UPDATE video SET status=1 WHERE video_id=1004;")
        await revoked(adapter, alternate)
        sql("UPDATE video SET status=2 WHERE video_id=1004;")
        await revoked(adapter, alternate)
        updated = await adapter.identity(user, "1004")
        assert updated["asset"]["sourceVersion"] == version
        assert updated["asset"]["revocationEpoch"] == identity["asset"]["revocationEpoch"] + 2
        active = await adapter.grant(updated)
        await adapter.checkpoint(active, "DISPATCH")
        try:
            await adapter.revoke(active)
        except AgentError:
            print("Service-token revoke HTTP status sequence", revocations)
            raise
        assert revocations == [401, 401, 401, 200]
        await revoked(adapter, active)
        assert sql("SELECT COUNT(*) FROM agent_media_processing_grant WHERE revoked_at IS NOT NULL;") == "1"
        print("PASS idempotent grants, silent audio refused, epoch revocation and service-only revoke")
        return {
            "revokeHttp": revocations,
            "epochs": [item["asset"]["revocationEpoch"] for item in (identity, updated)],
            "sampledAtMs": [frame["atMs"] for frame in media["frames"]],
        }


async def revoked(adapter, grant):
    try:
        await adapter.checkpoint(grant, "COMMIT")
    except AgentError as error:
        assert error.code == "FORBIDDEN"
    else:
        raise AssertionError("Revoked grant still usable")
