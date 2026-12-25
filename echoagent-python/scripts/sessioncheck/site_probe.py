"""The A1–A5 browser matrix on one loopback origin, using only disposable website data."""

import asyncio
import json
import os
import secrets
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import HTTPException, Request

from echoagent.business import SHANGHAI

if __package__:
    from .browser_probe import application
    from .daily_probe import fixture
    from .media_probe import BLUE, MODEL, OBJECT, RED, serving, vision
    from .processing_probe import MIGRATION
else:
    from browser_probe import application
    from daily_probe import fixture
    from media_probe import BLUE, MODEL, OBJECT, RED, serving, vision
    from processing_probe import MIGRATION

RUNNER = Path(__file__).resolve().parents[1] / "browsercheck/site.cjs"
# Both IDs round to the same IEEE-754 number. They must stay distinct end to end.
VIDEO, EMPTY = "1912345678901234567", "1912345678901234568"


def seed(sql, bucket):
    today, days, counts = fixture(sql)
    sql(f"""
        SET @day=DATE('{days[0]}');
        ALTER TABLE user_stats ADD last_online_reward_date DATE;
        UPDATE user_stats SET coin_count=0;
        CREATE TABLE category(category_id INT PRIMARY KEY,category_name VARCHAR(20),create_time DATETIME);
        INSERT INTO category VALUES(1,'测试分区',@day);
        ALTER TABLE video ADD file_url VARCHAR(255);
        INSERT INTO video VALUES
          ({VIDEO},43,8,2,0,'红蓝切换','',@day,'/{bucket}/{OBJECT}'),
          ({EMPTY},43,8,2,0,'暂无反馈','',@day,'/{bucket}/{OBJECT}');
        INSERT INTO comment VALUES
          (9001,{VIDEO},55,'开场的红色很醒目',NULL,@day+INTERVAL 1 HOUR),
          (9002,{VIDEO},56,'中间的转场可以慢一点',NULL,@day+INTERVAL 2 HOUR),
          (9003,{VIDEO},55,'蓝色的结尾很舒服',NULL,@day+INTERVAL 3 HOUR);
        INSERT INTO bullet VALUES
          (9001,{VIDEO},55,'红色',3.5,@day+INTERVAL 1 HOUR),
          (9002,{VIDEO},56,'蓝色',5.5,@day+INTERVAL 2 HOUR);
        CREATE TABLE video_stats(video_id BIGINT PRIMARY KEY,view_count INT,bullet_count INT);
        INSERT INTO video_stats SELECT v.video_id,0,COUNT(b.bullet_id)
          FROM video v LEFT JOIN bullet b USING(video_id) GROUP BY v.video_id;
    """)
    sql(MIGRATION.read_text(encoding="utf-8"))
    return today, days, counts


def feedback(sql):
    rows = sql(f"""
        SELECT v.video_id,COUNT(DISTINCT c.comment_id),COUNT(DISTINCT b.bullet_id)
          FROM video v LEFT JOIN comment c USING(video_id) LEFT JOIN bullet b USING(video_id)
          WHERE v.video_id IN ({VIDEO},{EMPTY}) GROUP BY v.video_id;
    """)
    return {vid: [int(c), int(b)] for vid, c, b in (s.split("\t") for s in rows.splitlines())}


def website_routes(api, url, tokens, calls):
    @api.get("/api/video/list")
    @api.get("/api/category")
    async def listing(request: Request):
        path = request.url.path.removeprefix("/api")
        async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
            response = await client.get(url + path, params=request.query_params)
        result = response.raise_for_status().json()
        assert result["code"] == 200 and isinstance(result["data"], list)
        if result["data"]:
            calls[path] += 1
        return result

    @api.post("/api/user/online")
    async def online(request: Request):
        auth = request.headers.get("authorization", "")
        if auth.removeprefix("Bearer ") not in tokens.values():
            raise HTTPException(401)
        async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
            response = await client.post(url + "/user/online", headers={"Authorization": auth})
        result = response.raise_for_status().json()
        assert result["code"] == 200 and result["data"]["coinCount"] == 1
        calls["/user/online"] += 1
        return result


def browser(payload, private):
    proc = subprocess.run(
        ["node", RUNNER],
        input=json.dumps(payload).encode(),
        env={k: v for k, v in os.environ.items() if not k.startswith("ECHO_")},
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        timeout=360,
    )
    if any(secret.encode() in proc.stdout + proc.stderr for secret in private):
        raise RuntimeError("Refusing browser output containing credentials")
    if proc.returncode:
        raise RuntimeError(f"Playwright failed: {proc.stderr.decode(errors='replace')[:450]}")
    report = json.loads(proc.stdout)
    assert report["blockedWrites"] == 0
    if payload.get("modelName"):
        total = 3 if payload.get("modelFollowups") else 1
        assert report["mode"] == "site-model" and report["total"] == len(report["cases"]) == total
        assert report["passed"] == sum(row["passed"] for row in report["cases"])
        return report
    assert report["mode"] == "site"
    assert report["passed"] == report["total"] == len(report["cases"]) == 17
    assert all(row["passed"] for row in report["cases"])
    return report


def provider_request(request, model, private):
    """Only allow the configured local adapter, with its own dummy credential."""
    if request.method != "POST" or str(request.url) != model["model_url"] + "/chat/completions":
        raise AssertionError("Unexpected provider destination")
    if request.headers.get_list("authorization") != ["Bearer " + model["model_token"]]:
        raise AssertionError("Unexpected provider credential")
    headers = b"\n".join(k + b":" + v for k, v in request.headers.raw)
    if "cookie" in request.headers or any(s.encode() in headers + request.content for s in private):
        raise AssertionError("Website data in provider credentials or body")
    if json.loads(request.content)["model"] != model["model_name"]:
        raise AssertionError("Unexpected provider model")


def model_result(report, model, attempts, statuses, unchanged):
    """Persist a valid terminal miss, including a timeout or unexpected clarification."""
    rows = report["cases"]
    assert len(rows) in (1, 3)
    metrics = report["metricRequests"]
    per_turn = []
    for i, row in enumerate(rows):
        assert row["id"] == ("A1-first", "A1-follow", "A1-back")[i] and row["turn"] == i + 1
        skipped = row["status"] == "SKIPPED"
        assert skipped == (i > 0 and rows[i - 1]["status"] != "SUCCEEDED")
        if skipped:
            assert row["error"] == "PREVIOUS_TURN_FAILED" and not (row["passed"] or row["refreshed"])
            assert row["totalModelCalls"] == row["artifactCount"] == row["evidenceCount"] == 0
        day, expected = report["days"][i], report["sql_counts"][1001][i]
        per_turn.append(
            {
                "browser": row["passed"] and row["refreshed"] and row["status"] == "SUCCEEDED",
                "modelMeter": row["totalModelCalls"] > 0 if i == 0 else row["totalModelCalls"] == 0,
                "metric": metrics[i : i + 1] == [(1001, day)],
                "sqlEvidence": row["evidenceCount"] == 1
                and row.get("values") == [{"date": day, "value": expected}],
                "noArtifacts": row["artifactCount"] == 0,
            }
        )
    checks = {
        "provider": bool(statuses) and len(statuses) == attempts and all(s == 200 for s in statuses),
        "author": report["authorizations"] == [("1001", True)],
        "noOtherReads": not (report["mediaWindows"] or report["feedbackSnapshots"] or report["visionCalls"]),
        "noFeedbackWrites": unchanged,
    }
    common = all(checks.values())
    checks.update({key: all(t[key] for t in per_turn) for key in per_turn[0]})
    meter_matches = sum(row["totalModelCalls"] for row in rows) == attempts
    checks["modelMeter"] &= meter_matches
    checks["metric"] &= len(metrics) == len(rows)
    verified = common and meter_matches and len(metrics) <= len(rows)
    return {
        **report,
        "modelName": model["model_name"],
        "modelPolicy": "first-guided-structured",
        "modelRequests": attempts,
        "modelHttp": statuses,
        "checks": checks,
        "passed": sum(all(t.values()) for t in per_turn) if verified else 0,
    }


def verify_site(url, sql, password, dist, redis, objects, *, model=None, followups=False):
    today, days, counts = seed(sql, objects.env["SITE_MEDIA_BUCKET"])
    before = feedback(sql)
    assert before == {VIDEO: [3, 2], EMPTY: [0, 0]}
    key, tokens, calls = secrets.token_hex(32), {}, Counter()
    private = {password, key}
    observations, metrics, snapshots, windows = [], [], [], []
    grants = set()
    model_http = []
    attempts = 0
    totals = "SELECT (SELECT COUNT(*) FROM comment),(SELECT COUNT(*) FROM bullet)"
    initial_totals = sql(totals) if model else None

    async def on_login(uid, token):
        await asyncio.to_thread(redis.verify_session, uid, {"Authorization": "Bearer " + token})
        tokens[uid] = token

    async def record(request):
        nonlocal attempts
        if model and not str(request.url).startswith(url + "/internal/agent/"):
            provider_request(request, model, private)
            attempts += 1
            return
        path, params = request.url.path, request.url.params
        if path == "/api/internal/agent/metrics":
            assert params["metric"] == "bullet_count"
            metrics.append((int(params["videoId"]), params["date"]))
        elif path == "/api/internal/agent/feedback-snapshot":
            body = json.loads(request.content)
            snapshots.append((str(body["videoId"]), body["sources"]))
        elif path == "/api/internal/agent/video-content-media":
            windows.append((params["videoId"], int(params["startMs"]), int(params["endMs"])))
        elif path == "/api/internal/agent/creator-publications":
            raise AssertionError("Unexpected publication attempt")

    async def authorize(response):
        if model and str(response.request.url) == model["model_url"] + "/chat/completions":
            model_http.append(response.status_code)
        if response.request.url.path == "/api/internal/agent/authorize":
            [target] = json.loads(response.request.content)["videoIds"]
            await response.aread()
            allowed = response.raise_for_status().json()["videoIds"]
            grants.add((str(target), str(target) in map(str, allowed)))

    with (
        serving(vision(key, observations)) as endpoint,
        patch.dict(
            os.environ,
            ECHO_VIDEO_BASE_URL=endpoint + "/v1",
            ECHO_VIDEO_MODEL=MODEL,
            ECHO_VIDEO_API_KEY=key,
            ECHO_VIDEO_TRANSCRIPT_QUERY="1",
        ),
    ):
        api = application(url, password, dist.resolve(), private, on_login=on_login, model=model)
        website_routes(api, url, tokens, calls)
        with serving(api) as origin:
            if model and model["model_url"] in {
                url.removesuffix("/api") + "/v1",
                origin + "/v1",
                endpoint + "/v1",
            }:
                raise ValueError("The provider must use a separate port")
            api.state.service.client.event_hooks["request"].append(record)
            api.state.service.client.event_hooks["response"].append(authorize)
            report = browser(
                dict(
                    origin=origin,
                    password=password,
                    days=days,
                    counts=counts,
                    videoId=VIDEO,
                    emptyVideoId=EMPTY,
                    account="user43@example.org",
                    otherAccount="user88@example.org",
                    **({"modelName": model["model_name"]} if model else {}),
                    **({"modelFollowups": True} if followups else {}),
                ),
                private,
            )
    assert datetime.now(SHANGHAI).date() == today, "Repeat the run after Shanghai midnight"
    assert tokens.keys() == ({43} if model else {43, 88}) and len(set(tokens.values())) == len(tokens)
    assert calls["/video/list"] and calls["/category"] and calls["/user/online"], calls
    assert feedback(sql) == before
    report.update(
        website="spring-mvc-loopback",
        sessions="redis",
        jwtSessionsVerified=len(tokens),
        homepage=dict(calls),
        objectStore="minio",
        vision=MODEL,
        syntheticMedia=True,
        publishing=False,
        days=days,
        sql_counts=counts,
        metricRequests=metrics,
        authorizations=sorted(grants),
        commentsAndBulletsUnchanged=before,
        feedbackSnapshots=snapshots,
        mediaWindows=windows,
        visionCalls=len(observations),
    )
    if model:
        return model_result(report, model, attempts, model_http, sql(totals) == initial_totals)
    expected = [(1001, d) for d in days] + [(v, d) for v in (1001, 1002, 1001) for d in days[:2]]
    assert Counter(metrics) == Counter(expected), metrics
    assert {("1001", True), ("1002", True), ("2001", False), (VIDEO, True), (EMPTY, True)} <= grants
    assert snapshots == [(VIDEO, ["COMMENT"]), (EMPTY, ["COMMENT"])], snapshots
    assert windows and set(windows) == {(VIDEO, 2000, 6000)}, windows
    samples = [(2500, RED), (3500, RED), (4500, BLUE), (5500, BLUE)]
    assert observations and all(
        [(m["atMs"], m["observation"]) for m in row["moments"]] == samples for row in observations
    ), observations
    return {**report, "jpegSamples": samples}
