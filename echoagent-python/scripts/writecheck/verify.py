"""Only run via check.py against its private fixture and synthetic 30-second video."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import httpx

from echoagent import video
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.service import Service
from echoagent.video.materials import policy


def sql(statement):
    if os.name == "nt":
        port = int(Path("port").read_text())
        return (
            subprocess.check_output(
                [
                    sys.argv[1],
                    "--no-defaults",
                    "--protocol=TCP",
                    "--host=127.0.0.1",
                    f"--port={port}",
                    "--user=processor",
                    "--batch",
                    "--skip-column-names",
                    "--default-character-set=utf8mb4",
                    "bridgecheck",
                ],
                env={
                    **os.environ,
                    "MYSQL_PWD": Path("writerpw").read_text(),
                    "MYSQL_TEST_LOGIN_FILE": str(Path.cwd() / "unused"),
                },
                input=statement.encode("utf-8"),
            )
            .decode("utf-8")
            .strip()
        )
    process = subprocess.run(
        [
            sys.argv[1],
            f"--defaults-file={Path.cwd() / 'private.cnf'}",
            "--no-login-paths",
            "--protocol=SOCKET",
            f"--socket={Path.cwd() / 'sql.sock'}",
            "-uroot",
            "--batch",
            "--skip-column-names",
            "--default-character-set=utf8mb4",
            "bridgecheck",
        ],
        input=statement,
        text=True,
        capture_output=True,
        check=True,
    )
    return process.stdout.strip()


def counts(comments, bullets):
    actual = sql("""SELECT (SELECT COUNT(*) FROM comment), (SELECT COUNT(*) FROM bullet),
             comment_count,bullet_count,bullet_revision FROM video_stats WHERE video_id=1001""")
    assert tuple(map(int, actual.split())) == (comments, bullets, comments, bullets, bullets), actual


class PublicationTransport(httpx.AsyncHTTPTransport):
    async def handle_async_request(self, request):
        assert str(request.url.host) == "127.0.0.1"
        if request.url.path.endswith("/creator-publications") and Path("delay").exists():
            request.extensions["timeout"]["read"] = 2.0
        return await super().handle_async_request(request)


async def synthetic(*args, **kwargs):
    samples = [1000, 11000, 21000]
    return {
        "kind": "video-content-v1",
        "model": "synthetic-writecheck",
        "sampling": policy(),
        "sampledAtMs": samples,
        "transcript": "",
        "transcriptSegments": [],
        "transcriptPrecision": "CLIP",
        "coverage": "SAMPLED_FRAMES",
        "videoId": 1001,
        "startMs": 0,
        "endMs": 30000,
        "moments": [{"atMs": ms, "observation": "合成场景"} for ms in samples],
        "summary": "临时合成样本",
        "sourceVersion": "b" * 64,
    }


def service():
    endpoint = "http://127.0.0.1:" + str(int(Path("http").read_text()))
    return Service(
        Settings(database="sqlite+aiosqlite:///agent.db", bridge_url=endpoint, allow_publish=True),
        transport=PublicationTransport(trust_env=False),
    )


async def crash_after_ack(rid):
    """Explicit replay in a fresh process. Exit after the Java ACK but before the local receipt."""
    svc = service()
    app = build_app()
    app.state.service = svc
    await svc.start()
    try:
        publish = svc.bridge.publish

        async def interrupt(principal, batch):
            await publish(principal, batch)
            os._exit(71)

        svc.bridge.publish = interrupt
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + Path("owner").read_text()},
        ) as client:
            path = f"/api/agent/runs/{rid}/creator-draft"
            frozen = (await client.get(path)).json()
            assert frozen["state"] == "PUBLISHING"
            response = await client.post(path + "/confirm", json={"items": frozen["items"]})
            raise AssertionError(f"Expected interruption after ACK, got HTTP {response.status_code}")
    finally:
        await svc.close()


async def check_kind(app, client, principal, kind, initial):
    svc = app.state.service
    base = svc.bridge.base_url
    headers = {"Authorization": "Bearer " + principal.token}
    outsider = {"Authorization": "Bearer " + Path("other").read_text()}

    async def submit(body, auth=None):
        return await svc.client.post(base + "/creator-publications", headers=auth or headers, json=body)

    async def calls():
        return (await svc.client.get(base + "/proof", headers=headers)).json()["calls"]

    bullet = kind == "DANMAKU"
    label = "弹幕" if bullet else "评论"
    before_preview = await calls()
    made = await client.post("/api/agent/runs", json={"message": f"给视频1001写{label}草稿"})
    assert made.status_code == 202, made.text
    snap = made.json()
    rid = snap["runId"]
    if task := svc.inflight.get(rid):
        await task
    path = f"/api/agent/runs/{rid}/creator-draft"
    url = path + "/confirm"
    draft = (await client.get(path)).json()
    assert draft["state"] == "DRAFT" and draft["kind"] == kind, draft
    items = draft["items"][:2]
    if bullet:
        items[0]["playbackMs"], items[1]["playbackMs"] = 1, 29999
    batch = {"videoId": "1001", "kind": kind, "items": items}
    start = await calls()
    assert start == before_preview, "Preview unexpectedly sent a publication request"
    counts(*initial)
    assert (await submit(batch, outsider)).status_code == 403
    assert (await submit(batch, {"Authorization": "Bearer invalid"})).status_code == 401
    # Fail the second item only, after a MyBatis insert or bullet ingestion already ran.
    invalid = {**items[1], "playbackMs": 30000 if bullet else 1}
    rejected = await submit({**batch, "items": [items[0], invalid]})
    assert rejected.status_code == 400 and rejected.json()["code"] == "INVALID_DRAFT"
    counts(*initial)
    # Two simultaneous retries hit the actual SELECT ... FOR UPDATE in the website.
    extra = [{**item, "id": str((110 if bullet else 210) + i)} for i, item in enumerate(items)]
    concurrent = {**batch, "items": extra}
    replies = await asyncio.gather(submit(concurrent), submit(concurrent))
    assert all(r.status_code == 200 and r.json() == {"published": True} for r in replies), replies
    written = (initial[0], 2) if bullet else (2, 0)
    counts(*written)
    # A new first item must roll back if the second ID already has different content.
    conflict = await submit({**batch, "items": [items[0], {**extra[1], "text": "已有编号换内容"}]})
    assert conflict.status_code == 409 and conflict.json() == {"code": "DRAFT_CONFLICT"}
    counts(*written)
    assert await calls() == start + 5
    print(
        kind,
        "PASS wrong author, invalid auth, rollback, concurrent SQL replay, conflict 409 DRAFT_CONFLICT rollback",
        flush=True,
    )

    async def confirm(chosen=items):
        return await client.post(url, json={"items": chosen})

    before = await calls()
    sql("UPDATE video SET is_delete=1 WHERE video_id=1001")
    assert (await confirm()).status_code == 403
    assert (await client.get(path)).json()["state"] == "DRAFT"
    sql("UPDATE video SET is_delete=0 WHERE video_id=1001")
    counts(*written)
    Path("delay").touch()
    pending = await asyncio.gather(confirm(), confirm(), confirm())
    assert sorted((r.status_code, r.json().get("code")) for r in pending) == [
        (409, "DRAFT_CONFLICT"),
        (409, "DRAFT_CONFLICT"),
        (503, "BUSINESS_TIMEOUT"),
    ], pending
    assert not Path("delay").exists(), "The Java transaction did not finish before timeout"
    final = (initial[0], 4) if bullet else (4, 0)
    counts(*final)
    assert (await client.get(path)).json()["state"] == "PUBLISHING"
    assert (await confirm([{**items[0], "text": "改稿"}])).status_code == 409
    assert await calls() == before + 2
    sql("UPDATE video SET user_id=44 WHERE video_id=1001")
    assert (await confirm()).status_code == 403
    assert (await client.get(path)).json()["state"] == "PUBLISHING"
    sql("UPDATE video SET user_id=43 WHERE video_id=1001")
    assert await calls() == before + 3
    await svc.close()
    app.state.service = None
    child = subprocess.run([sys.executable, "-B", __file__, "--crash-after-ack", rid], timeout=30)
    assert child.returncode == 71, child.returncode
    svc = app.state.service = service()
    await svc.start()
    frozen = (await client.get(path)).json()
    assert frozen["state"] == "PUBLISHING" and frozen["items"] == items
    assert (await confirm(items[::-1])).status_code == 409
    assert (await confirm([items[0], draft["items"][2]])).status_code == 409
    assert await calls() == before + 4
    counts(*final)
    responses = await asyncio.gather(confirm(), confirm(), confirm())
    for response in responses:
        assert response.status_code == 200 and response.json()["state"] == "PUBLISHED", response.text
        assert response.json()["items"] == items
    assert (await confirm()).json()["state"] == "PUBLISHED"
    assert await calls() == before + 5
    counts(*final)
    table = "bullet" if bullet else "comment"
    for row in items:
        ident = int(row["id"])
        assert (
            sql(f"SELECT content FROM {table} WHERE {table}_id={ident} AND user_id=43 AND video_id=1001")
            == row["text"]
        )
        if bullet:
            assert (
                int(sql(f"SELECT ROUND(playback_time*1000) FROM bullet WHERE bullet_id={ident}"))
                == row["playbackMs"]
            )
    print(
        kind,
        "PASS no preview write, deletion, timeout, revoked retry, exit after ACK, reorder and replacement conflicts, explicit frozen replay",
        flush=True,
    )
    return final


async def main():
    svc = service()
    video.analyze = synthetic
    app = build_app()
    app.state.service = svc
    await svc.start()
    try:
        p = await svc.bridge.principal(Path("owner").read_text())
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + p.token},
        ) as client:
            counts(0, 0)
            first = await check_kind(app, client, p, "COMMENT", (0, 0))
            await check_kind(app, client, p, "DANMAKU", first)
        counts(4, 4)
        print("PASS committed comment=4 bullet=4 comment_count=4 bullet_count=4 bullet_revision=4")
    finally:
        if app.state.service:
            await app.state.service.close()


if __name__ == "__main__":
    asyncio.run(crash_after_ack(sys.argv[2]) if sys.argv[1] == "--crash-after-ack" else main())
