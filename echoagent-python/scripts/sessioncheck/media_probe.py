"""Disposable object store, silent FFmpeg fixture and loopback HTTP verification of the media bridge."""

import asyncio
import base64
import json
import os
import secrets
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from threading import Thread
from unittest.mock import patch

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from minio import Minio
from PIL import Image

from echoagent.app import build_app
from echoagent.config import Settings

if __package__:
    from .processing_probe import verify_processing
else:
    from processing_probe import verify_processing

HOST = "127.0.0.1"
OBJECT = "synthetic.mp4"
MODEL = "fixture-jpeg-colour"
POINTS = [500, 1500, 2500, 3500]
RED, BLUE = "红色", "蓝色"


def clip(ffmpeg, work, first, last, duration=4):
    path = work / (first + ".mp4")
    subprocess.run(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c={first}:d={duration}:s=320x180:r=20,drawbox=color={last}:t=fill:enable='gte(t,{duration // 2})'",
            "-an",
            "-c:v",
            "mpeg4",
            "-threads",
            "1",
            "-pix_fmt",
            "yuv420p",
            path,
        ],
        cwd=work,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
        timeout=20,
    )
    return path


@dataclass
class Objects:
    process: subprocess.Popen
    client: Minio
    env: dict
    original: Path
    replacement: Path

    def upload(self, reverse=False):
        if self.process.poll() is not None:
            raise RuntimeError("Fixture MinIO no longer running")
        path = self.replacement if reverse else self.original
        self.client.fput_object(self.env["SITE_MEDIA_BUCKET"], OBJECT, str(path), content_type="video/mp4")


def wait_for_storage(proc, data, client):
    # The random credentials must work on an empty store, after this process initialized our directory.
    deadline = time.monotonic() + 30
    while proc.poll() is None and time.monotonic() < deadline:
        if (data / ".minio.sys/format.json").is_file():
            if client.list_buckets():
                raise RuntimeError("Expected empty MinIO")
            return
        time.sleep(0.1)
    raise RuntimeError("Private MinIO failed to initialize")


def clips(work, ffmpeg, duration=4):
    bin_dir = work / "tools"
    bin_dir.mkdir()
    binary = bin_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    shutil.copy2(ffmpeg.resolve(strict=True), binary)
    original = clip(binary, work, "red", "blue", duration)
    replacement = clip(binary, work, "blue", "red", duration)
    return original, replacement


def site_env(work, user, password, port, bucket):
    return dict(
        SITE_MEDIA_USER=user,
        SITE_MEDIA_PASSWORD=password,
        SITE_MEDIA_PORT=str(port),
        SITE_MEDIA_BUCKET=bucket,
        SITE_PROCESSOR_PASSWORD=secrets.token_hex(24),
        SITE_PROCESSING_TOKEN=secrets.token_hex(32),
        PATH=str(work / "tools") + os.pathsep + os.environ["PATH"],
    )


@contextmanager
def media(work, server, ffmpeg, port, *, duration=4):
    original, replacement = clips(work, ffmpeg, duration)
    store = work / "minio"
    store.mkdir()
    endpoint = f"{HOST}:{port}"
    user, password = secrets.token_hex(8), secrets.token_hex(24)
    bucket = "bridge-" + secrets.token_hex(8)
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "PATH", "LANG", "LC_ALL"}}
    env.update(
        HOME=str(work),
        TMPDIR=str(work),
        MINIO_ROOT_USER=user,
        MINIO_ROOT_PASSWORD=password,
        MINIO_BROWSER="off",
        MINIO_UPDATE="off",
    )
    with (work / "minio.log").open("wb") as output:
        proc = subprocess.Popen(
            [server.resolve(strict=True), "server", "--quiet", "--address", endpoint, store],
            env=env,
            cwd=work,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    try:
        client = Minio(endpoint, user, password, secure=False)
        wait_for_storage(proc, store, client)
        client.make_bucket(bucket)
        site = site_env(work, user, password, port, bucket)
        objects = Objects(proc, client, site, original, replacement)
        objects.upload()
        yield objects
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


@contextmanager
def serving(app):
    """Bind the socket before starting Uvicorn so no existing endpoint can be substituted."""
    with socket.socket() as listener:
        listener.bind((HOST, 0))
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error", ws="none"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError("Loopback HTTP fixture did not start")
                time.sleep(0.05)
            yield f"http://{HOST}:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=15)
            if thread.is_alive():
                raise RuntimeError("Loopback HTTP fixture did not close")


def colour(encoded):
    with Image.open(BytesIO(base64.b64decode(encoded, validate=True)), formats=["JPEG"]) as image:
        assert image.size == (640, 360)
        r, g, b = image.convert("RGB").getpixel((320, 180))
    if r > 200 and b < 50 and g < 50:
        return RED
    if b > 200 and r < 50 and g < 50:
        return BLUE
    raise AssertionError("Unexpected frame colour")


def observe(payload):
    """No scripted timestamps or colours in the response. Inspect every supplied JPEG."""
    assert payload["model"] == MODEL
    system, user = payload["messages"]
    assert system["role"] == "system" and user["role"] == "user"
    transcript, *data = user["content"]
    assert transcript == {"type": "text", "text": "转写资料："}
    assert data and len(data) % 2 == 0
    moments = []
    for label, frame in zip(data[::2], data[1::2], strict=True):
        assert label["type"] == "text" and label["text"].startswith("atMs=")
        assert frame["type"] == "image_url"
        url = frame["image_url"]["url"]
        prefix = "data:image/jpeg;base64,"
        assert url.startswith(prefix)
        moments.append({"atMs": int(label["text"][5:]), "observation": colour(url[len(prefix) :])})
    return {"moments": moments, "summary": "、".join(dict.fromkeys(m["observation"] for m in moments))}


def vision(key, calls):
    app = FastAPI()

    @app.post("/v1/chat/completions")
    async def completions(request: Request):
        if request.headers.getlist("authorization") != ["Bearer " + key]:
            raise HTTPException(401)
        if not 0 < int(request.headers.get("content-length", "0")) <= 2_000_000:
            raise HTTPException(413)
        observation = observe(await request.json())
        calls.append(observation)
        message = {"role": "assistant", "content": json.dumps(observation)}
        return {"choices": [{"message": message}]}

    return app


def verify_media(work, url, sql, objects, owner, other, finish):
    # Keep the prior session probe's 1001 data unchanged.
    bucket = objects.env["SITE_MEDIA_BUCKET"]
    sql(
        "ALTER TABLE video ADD file_url VARCHAR(255);"
        f"UPDATE video SET duration=4,file_url='/{bucket}/{OBJECT}' WHERE video_id=1004;"
    )
    settings = Settings(bridge_url=url, database="sqlite+aiosqlite:///" + (work / "media.db").as_posix())
    calls, key = [], secrets.token_hex(32)
    read_http = {}

    errors = {
        "UNAUTHORIZED": "Bearer authentication is required",
        "FORBIDDEN": "Video is outside the authenticated scope",
        "VIDEO_VERSION_CHANGED": "Player media version is unavailable or changed; refresh the video",
    }

    def verify_reads(client, stage, endpoints, status, headers=None, code=None):
        labels = ("snapshot", "sse", "artifacts", "evidence", "html", "messages")
        read_http[stage] = {}
        for label, path in zip(labels, endpoints, strict=True):
            response = client.get(path, headers=headers)
            read_http[stage][label] = response.status_code
            assert response.status_code == status, (stage, label, response.status_code)
            if code:
                message = (
                    "Bearer authentication required"
                    if code == "UNAUTHORIZED" and "/reports/" in path
                    else errors[code]
                )
                assert response.json() == {"code": code, "message": message}

    def bridge(path, *, status=200, headers=None, **params):
        response = httpx.get(
            url + "/internal/agent/" + path,
            headers=headers or owner,
            params={"videoId": "1004", **params},
            trust_env=False,
            timeout=60,
        )
        assert response.status_code == status, (path, response.status_code)
        return response.json()

    source = bridge("video-source")
    version = source["sourceVersion"]
    assert int(source["durationMs"]) == 4000
    exact = bridge("video-content-frame", version=version, atMs=2000)
    assert int(exact["atMs"]) == 2000 and colour(exact["jpegBase64"]) == BLUE
    clipped = bridge("video-content-media", version=version, startMs=1000, endMs=3000, maxFrames=2)
    assert not clipped["audioBase64"]
    assert [(int(f["atMs"]), colour(f["jpegBase64"])) for f in clipped["frames"]] == [
        (1500, RED),
        (2500, BLUE),
    ]
    assert (
        bridge("video-content-frame", version=version, atMs=4000, status=400)["code"]
        == "INVALID_PLAYBACK_RANGE"
    )
    processing = asyncio.run(
        verify_processing(work, url, sql, owner, objects.env["SITE_PROCESSING_TOKEN"], version)
    )

    def submit(client, key):
        return client.post(
            "/api/agent/runs",
            headers={"Idempotency-Key": key},
            json={"message": "给视频1004生成第0秒到第4秒的内容报告。"},
        )

    def report(client, request_key, expected_version, colours, cost):
        path = submit(client, request_key).raise_for_status().headers["location"]
        snapshot, events = finish(client, path, calls=cost)
        assert snapshot["status"] == "SUCCEEDED", snapshot["errorCode"]
        [eid] = snapshot["answer"]["evidenceIds"]
        [html] = [event["data"]["url"] for event in events if event["type"] == "ARTIFACT_READY"]
        evidence = path + "/evidence/" + eid
        facts = client.get(evidence).raise_for_status().json()["videoContent"]
        assert str(facts["videoId"]) == "1004" and facts["sourceVersion"] == expected_version
        assert (facts["startMs"], facts["endMs"], facts["sampledAtMs"]) == (0, 4000, POINTS)
        assert (
            facts["coverage"] == "SAMPLED_FRAMES"
            and not facts["transcript"]
            and not facts["transcriptSegments"]
        )
        assert facts["model"] == MODEL and facts["moments"] == calls[-1]["moments"]
        assert [m["observation"] for m in facts["moments"]] == colours
        page = client.get(html).raise_for_status().text
        assert all(s in page for s in (expected_version, facts["summary"], "未获得可靠音频转写", eid))
        safe = json.dumps([events, facts, page], ensure_ascii=False)
        for secret in (
            key,
            owner["Authorization"].split()[1],
            objects.env["SITE_MEDIA_PASSWORD"],
            objects.env["SITE_PROCESSING_TOKEN"],
            "data:image/jpeg",
            "jpegBase64",
        ):
            assert secret not in safe
        return [
            path,
            path + "/events",
            path + "/artifacts",
            evidence,
            html,
            f"/api/agent/sessions/{snapshot['sessionId']}/messages",
        ], facts

    def agent():
        return serving(build_app(settings))

    def connect(base, headers=owner):
        return httpx.Client(base_url=base, headers=headers, timeout=75, trust_env=False)

    colours = [RED, RED, BLUE, BLUE]
    with (
        serving(vision(key, calls)) as endpoint,
        patch.dict(
            os.environ,
            ECHO_VIDEO_BASE_URL=endpoint + "/v1",
            ECHO_VIDEO_MODEL=MODEL,
            ECHO_VIDEO_API_KEY=key,
            ECHO_VIDEO_TRANSCRIPT_QUERY="1",
        ),
    ):
        with agent() as base, connect(base) as client:
            video = "/api/agent/videos/1004"
            identity = client.get(video + "/transcript/identity").raise_for_status().json()
            assert identity["asset"]["sourceVersion"] == version
            query = {"mode": "INTERVAL", "sourceVersion": version, "startMs": 0, "endMs": 4000}
            pending = client.post(video + "/transcript/query", json=query).raise_for_status().json()
            assert pending["status"] == "NOT_READY" and not pending["excerpts"]
            assert pending["missingRanges"] == [{"startMs": 0, "endMs": 4000}]
            assert not calls
            paths, original = report(client, "media-original", version, colours, 1)
            assert len(calls) == 1
            verify_reads(client, "owner", paths, 200)
            verify_reads(client, "differentAccount", paths, 404, headers=other)
            sql("UPDATE video SET status=1 WHERE video_id=1004;")
            assert bridge("video-source", status=403, headers=other)["code"] == "FORBIDDEN"
            assert bridge("video-source") == source
            with connect(base, other) as guest:
                forbidden = guest.post("/api/agent/runs", json={"message": "分析视频1004的画面"})
                denied_run, events = finish(guest, forbidden.raise_for_status().headers["location"])
            assert (denied_run["status"], denied_run["errorCode"]) == ("FAILED", "FORBIDDEN")
            assert not denied_run["answer"] and not any(e["type"] == "ARTIFACT_READY" for e in events)
            assert len(calls) == 1
            sql("UPDATE video SET status=2 WHERE video_id=1004;")
        with agent() as base, connect(base) as client:
            replay = submit(client, "media-original").raise_for_status()
            assert replay.headers["location"] == paths[0]
            before = len(calls)
            _, cached = report(client, "media-cache", version, colours, 0)
            cache_calls = len(calls) - before
            assert cached == original and cache_calls == 0
            index = video + "/index"
            assert client.get(index).raise_for_status().json()["status"] == "NOT_INDEXED"
            job = client.post(index).raise_for_status().json()["jobId"]
            deadline = time.monotonic() + 15
            while (record := client.get(index).raise_for_status().json())["status"] in ("QUEUED", "RUNNING"):
                assert time.monotonic() < deadline
                time.sleep(0.1)
            assert record["status"] == "READY" and record["jobId"] == job and record["completed"] == 1
            assert record["chunks"][0]["sampledAtMs"] == POINTS and len(calls) == 1
            assert client.get(index, headers=other).raise_for_status().json()["status"] == "NOT_INDEXED"

            def denied(stage, status, code):
                replay = submit(client, "media-original")
                assert replay.status_code == status and replay.json() == {
                    "code": code,
                    "message": errors[code],
                }
                verify_reads(client, stage, paths, status, code=code)

            sql("UPDATE video SET is_delete=1 WHERE video_id=1004;")
            denied("withdrawn", 403, "FORBIDDEN")
            sql("UPDATE video SET is_delete=0 WHERE video_id=1004;")
            # Replace the bytes under the same object key and duration without touching the DB.
            objects.upload(reverse=True)
            latest = bridge("video-source")["sourceVersion"]
            assert latest != version
            stale_index = client.get(index).raise_for_status().json()
            assert stale_index["status"] == "STALE" and not stale_index["chunks"]
            assert client.post(video + "/transcript/query", json=query).status_code == 409
            stale = bridge("video-content-frame", status=409, version=version, atMs=500)
            assert stale["code"] == "VIDEO_VERSION_CHANGED"
            denied("objectChanged", 409, "VIDEO_VERSION_CHANGED")
            assert len(calls) == 1
            fresh_paths, replaced = report(client, "media-replaced", latest, colours[::-1], 1)
            assert len(calls) == 2
            httpx.get(
                url + "/user/logout", params={"userId": 43}, headers=owner, trust_env=False
            ).raise_for_status()
            denied("logout", 401, "UNAUTHORIZED")
            verify_reads(client, "logoutNewVersion", fresh_paths, 401, code="UNAUTHORIZED")
            assert bridge("video-source", status=401)["code"] == 401  # Website JWT interceptor
    result = {
        "provider": MODEL,
        "calls": len(calls),
        "sampledAtMs": original["sampledAtMs"],
        "coverage": original["coverage"],
        "versions": [item["sourceVersion"] for item in (original, replaced)],
        "observations": [[m["observation"] for m in call["moments"]] for call in calls],
        "agentRestartCacheCalls": cache_calls,
        "processing": processing,
        "index": [record["status"], stale_index["status"]],
        "transcript": {"status": pending["status"], "missingRanges": pending["missingRanges"]},
        "readEndpoints": len(paths),
        "observedHttp": read_http,
        "assertedHttp": {"differentAccount": 404, "withdrawn": 403, "objectChanged": 409, "logout": 401},
    }
    print("MEDIA_RESULT " + json.dumps(result, ensure_ascii=False, sort_keys=True))
    return result
