"""A4/A5 parity on an isolated Spring website. Never forward writes or confirm a draft."""

import argparse
import hashlib
import json
import os
import secrets
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from blind_provider import MockStrongModel
from compare_demo import BASE, facts
from sessioncheck import check, compare_agents, java_draft_model, media_probe
from sessioncheck.redis_probe import SessionRedis

from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.task_view import AUTONOMOUS_VERSION

MODEL = "https://offline.invalid/v1"
CASES = {
    "comments": "给视频1004生成昨天的观众反馈报告，只看评论",
    "history": "打开上次视频1004的评论反馈报告",
    "danmaku": "给视频1004生成昨天的观众反馈报告，只看弹幕",
    "both": "给视频1004生成昨天的观众反馈报告",
    "textOnly": "给视频1004生成昨天的评论和弹幕反馈报告，不看画面",
    "grounded": "视频1004昨天的评论和弹幕，结合第2秒到第6秒画面生成反馈报告",
    "quick": "分析视频1004昨天的评论和弹幕反馈",
    "commentPreview": "给视频1004第2秒到第6秒写两条评论草稿",
    "bulletPreview": "给视频1004第2秒到第6秒写三条弹幕草稿",
    "danmakuPreview": "视频1004第2秒到第6秒，参考昨天的评论区反馈给我拟三条弹幕草稿",
}


def seed(sql, bucket):
    """Comments store Shanghai DATETIME. Bullet TIMESTAMP is read in a UTC SQL session."""
    today = datetime.now(SHANGHAI).date()
    day = today - timedelta(days=1)
    sql(f"""
        SET @d=TIMESTAMP('{day}');
        SET @utc=@d-INTERVAL 8 HOUR;
        ALTER TABLE video ADD file_url VARCHAR(255);
        UPDATE video SET duration=8, file_url='/{bucket}/{media_probe.OBJECT}' WHERE video_id=1004;
        INSERT INTO comment VALUES
          (9101,1004,55,'建议保留开头的红色画面',NULL,@d),
          (9102,1004,56,'转场节奏可以再慢一些',NULL,@d+INTERVAL 23 HOUR),
          (9103,1004,56,'评论上界外',NULL,@d+INTERVAL 1 DAY);
        INSERT INTO bullet VALUES
          (9101,1004,55,'区间前',1,@utc),
          (9102,1004,56,'红色好看',2,@utc+INTERVAL 1 HOUR),
          (9103,1004,55,'蓝色很舒服',5.5,@utc+INTERVAL 22 HOUR),
          (9104,1004,56,'播放上界外',6,@utc+INTERVAL 23 HOUR),
          (9105,1004,55,'发送时间上界外',4,@utc+INTERVAL 1 DAY);
    """)
    return today


class Relay:
    """Allow just the fixture's read surface and record both attempted and successful calls."""

    def __init__(self, site, owner, other):
        self.tokens = {headers["Authorization"] for headers in (owner, other)}
        self.published = self.rejected = 0
        self.snapshots = []
        self.media = []
        self.frames = []
        self.read_topics = {}

        @asynccontextmanager
        async def lifespan(app):
            async with httpx.AsyncClient(trust_env=False, timeout=60) as client:
                app.state.client = client
                yield

        app = self.app = FastAPI(openapi_url=None, lifespan=lifespan)
        methods = dict.fromkeys(
            (
                "principal",
                "video-context",
                "content-identity",
                "metrics",
                "danmaku-analysis",
                "video-source",
                "video-content-media",
                "video-content-frame",
            ),
            "GET",
        )
        methods.update(dict.fromkeys(("authorize", "authorize-readable", "feedback-snapshot"), "POST"))

        @app.api_route("/api/internal/agent/{name:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
        async def relay(name: str, request: Request):
            auth = request.headers.get("authorization")
            if name == "creator-publications":
                self.published += 1
            if auth not in self.tokens or methods.get(name) != request.method:
                self.rejected += 1
                print("REJECTED", name)
                return Response(status_code=403)
            body = await request.body()
            params = request.query_params
            result = await app.state.client.request(
                request.method,
                site + "/internal/agent/" + name,
                params=params,
                content=body,
                headers={
                    "Authorization": auth,
                    "Content-Type": "application/json",
                    "Accept": request.headers.get("accept", "*/*"),
                },
            )
            if name == "feedback-snapshot":
                self.snapshots.append((json.loads(body), result))
            if name == "video-content-media":
                self.media.append((int(params["startMs"]), int(params["endMs"])))
            if name == "video-content-frame":
                self.frames.append(int(params["atMs"]))
            return Response(
                result.content, status_code=result.status_code, media_type=result.headers.get("Content-Type")
            )

    def safety(self):
        assert self.published == 0, "Publication attempt in preview flow"
        assert self.rejected == 0, "Unexpected bridge call"


class Transport(httpx.AsyncHTTPTransport):
    def __init__(self, bridge, vision, key):
        super().__init__(trust_env=False)
        self.model = MockStrongModel()
        self.bridge = bridge + "/internal/agent/"
        self.vision = vision + "/v1/chat/completions"
        self.key = key
        self.calls = []

    async def handle_async_request(self, request):
        auth = request.headers.get("authorization")
        if str(request.url) == MODEL + "/chat/completions" and auth == "Bearer offline":
            reply = self.model(request)
            schema = json.loads(request.content).get("response_format", {}).get("json_schema", {})
            action = schema.get("name", "other")
            calls = reply.json()["choices"][0]["message"].get("tool_calls")
            if calls:
                action = calls[0]["function"]["name"]
            self.calls.append(action)
            return reply
        if str(request.url).startswith(self.bridge) or (
            str(request.url) == self.vision and auth == "Bearer " + self.key
        ):
            return await super().handle_async_request(request)
        raise AssertionError("Unexpected request outside disposable site")


def originals(sql, today):
    """Independent SQL oracle, including exact send time and millisecond position."""
    rows = sql(f"""
        SET @end=TIMESTAMP('{today}');
        SET @lower=@end-INTERVAL 1 DAY;
        SELECT CONCAT('C:',comment_id), 'COMMENT', content, create_time, NULL
          FROM comment WHERE video_id=1004 AND create_time >= @lower AND create_time < @end
        UNION ALL
        SELECT CONCAT('D:',bullet_id), 'DANMAKU', content, create_time+INTERVAL 8 HOUR,
               ROUND(playback_time*1000)
          FROM bullet WHERE video_id=1004 AND create_time >= @lower-INTERVAL 8 HOUR
          AND create_time < @end-INTERVAL 8 HOUR;
    """)
    result = {}
    for line in rows.splitlines():
        key, source, text, sent, position = line.split("\t")
        when = datetime.fromisoformat(sent).replace(tzinfo=SHANGHAI)
        result[key] = source, text, when, None if position == "NULL" else int(position)
    assert len(result) == 6
    assert sorted(k for k, v in result.items() if v[-1] is not None and 2000 <= v[-1] < 6000) == [
        "D:9102",
        "D:9103",
    ]
    return result


def sources(case):
    if case in ("comments", "danmakuPreview"):
        return ["COMMENT"]
    if case == "danmaku":
        return ["DANMAKU"]
    if case in ("commentPreview", "bulletPreview", "history"):
        return []
    return ["COMMENT", "DANMAKU"]


def scope_matches(scope, selected, today):
    q = scope.get("query", scope)
    end = datetime.fromisoformat(today.isoformat())
    return (
        str(q.get("videoId", q.get("video_id"))) == "1004"
        and sorted(scope["sources"]) == selected
        and datetime.fromisoformat(q["start"]) == end - timedelta(days=1)
        and datetime.fromisoformat(q["end"]) == end
    )


def matches(rows, expected, *, require_ids=True):
    """The Java JSON pool omits IDs. In that projection compare exact multisets."""
    if len(rows) != len(expected):
        return False
    remaining = expected.copy()
    for row in rows:
        position = row.get("playbackMs")
        value = (
            row["source"],
            row["text"],
            datetime.fromisoformat(row["createdAt"]),
            None if position is None else int(position),
        )
        key = row.get("id")
        if not require_ids and key is None:
            key = next((k for k, v in remaining.items() if value == v), None)
        if remaining.pop(key, None) != value:
            return False
    return not remaining


def exports(reads, selected, expected, today):
    result = []
    for request, response in reads:
        items, receipts = [], []
        if response.status_code == 200:
            for line in response.iter_lines():
                entry = json.loads(line)
                if "unit" in entry:
                    items.append(entry["unit"])
                else:
                    receipts.append(entry["receipt"])
        checked = dict(
            http=response.status_code,
            sources=sorted(request["sources"]),
            rows=len(items),
            scope=scope_matches(request, selected, today),
            originals=matches(items, expected),
            receipt=len(receipts) == 1 and counts_match(receipts[0], expected),
        )
        result.append(checked)
    return result


def counts_match(receipt, expected):
    values = receipt["counts"]
    return all(
        int(values[k]) == sum(v[0] == source for v in expected.values())
        for k, source in (("comments", "COMMENT"), ("danmaku", "DANMAKU"))
    )


def clip_matches(clip, version):
    return (
        str(clip["videoId"]) == "1004"
        and clip["sourceVersion"] == version
        and (clip["startMs"], clip["endMs"]) == (2000, 6000)
        and clip["sampledAtMs"] == [2500, 3500, 4500, 5500]
        and [item["observation"] for item in clip["moments"]]
        == [media_probe.RED] * 2 + [media_probe.BLUE] * 2
    )


def links_match(topics, expected):
    return bool(topics) and all(
        topic["representatives"]
        and all(
            ref.get("id") in expected and ref["text"] == expected[ref["id"]][1]
            for ref in topic["representatives"]
        )
        for topic in topics
    )


def preview(draft, evidence, case, version, expected, read_topics=None):
    comment = case == "commentPreview"
    basis = draft["basis"]
    rows = draft["items"]
    links = basis["itemTopics"]
    clip = evidence[basis["videoEvidenceId"]]["videoContent"]
    points = [item["playbackMs"] for item in rows]
    checks = dict(
        draft=draft["state"] == "DRAFT" and str(draft["videoId"]) == "1004" and str(draft["userId"]) == "43",
        kind=draft["kind"] == ("COMMENT" if comment else "DANMAKU"),
        count=len(rows) == len({item["id"] for item in rows}) == (2 if comment else 3),
        positions=all(v is None if comment else type(v) is int and 2000 <= v < 6000 for v in points),
        clip=clip_matches(clip, version),
    )
    if case != "danmakuPreview":
        checks["topics"] = not links and basis["feedbackEvidenceId"] is None
    elif read_topics is not None:
        eid = basis["feedbackEvidenceId"]
        checks["topics"] = bool(
            evidence[eid]["feedback"]
            and set(links) == {item["id"] for item in rows}
            and set(links.values()) <= read_topics[eid]
        )
    else:
        feedback = evidence[basis["feedbackEvidenceId"]]["feedback"]
        topics = feedback["topics"]
        checks["topics"] = (
            set(links) == {item["id"] for item in rows}
            and set(links.values()) <= {t["id"] for t in topics}
            and links_match(topics, expected)
        )
    return dict(
        state=draft["state"],
        kind=draft["kind"],
        items=len(rows),
        positionsMs=points,
        topicLinks=len(links),
        checks=checks,
    )


def terminal(client, created):
    path = BASE + "/runs/" + str(UUID(created.json()["runId"]))
    assert created.headers["location"] == path
    response = client.get(path + "/events").raise_for_status()
    events = [json.loads(line[5:]) for line in response.iter_lines() if line.startswith("data:")]
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert events[-1]["type"] == "DONE" and sum(e["type"] == "DONE" for e in events) == 1
    snap = client.get(path).raise_for_status().json()
    assert snap["runId"] == created.json()["runId"] and snap["status"] == events[-1]["data"]["status"]
    return path, snap, [e["data"] for e in events if e["type"] == "ARTIFACT_READY"]


def report(client, path, artifact, proof, case, selected, expected, today, version, routes, *, python):
    aid = artifact["artifact_id"]
    assert aid == "rp_" + str(UUID(aid[3:]))
    routes["html"] = path + "/reports/" + aid
    assert artifact["url"] == routes["html"]
    routes["json"] = routes["html"] + "/json"
    html = client.get(routes["html"])
    data = client.get(routes["json"])
    checks = dict(
        html=html.status_code == 200 and "text/html" in html.headers["content-type"] and "反馈" in html.text,
        json=data.status_code == 200,
    )
    detail = dict(htmlHttp=html.status_code, jsonHttp=data.status_code, checks=checks)
    if data.status_code != 200:
        detail["jsonError"] = data.json().get("code")
        return detail
    obj = data.json()
    checks.update(
        scope=scope_matches(obj["scope"], selected, today),
        snapshot=datetime.fromisoformat(obj["dataAsOf"]) == datetime.fromisoformat(proof["dataAsOf"]),
        originals=matches(obj["originalSearchPool"], expected, require_ids=python),
        grounded=bool(obj["videoDetails"]) == (case == "grounded"),
        stable=client.get(routes["html"]).content == html.content
        and client.get(routes["json"]).content == data.content,
    )
    if python:
        checks.update(
            artifact=proof["artifactId"] == aid and proof["url"] == routes["html"],
            quotes=links_match(obj["topics"], expected)
            and all(ref["text"] in html.text for topic in obj["topics"] for ref in topic["representatives"]),
            range=all(obj["scope"][key] in html.text for key in ("start", "end")),
        )
        if case == "grounded":
            checks["clip"] = clip_matches(obj["videoDetails"], version)
    return detail


def opening_frame(client, observer, transport, svc, actor):
    """A video-level comment must not read the whole media stream to make a preview."""
    observer.frames.clear()
    observer.media.clear()
    observer.snapshots.clear()
    transport.calls.clear()
    created = client.post(BASE + "/runs", json={"message": "给视频1004写一条评论草稿"}).raise_for_status()
    path, snap, artifacts = terminal(client, created)
    assert snap["status"] == "SUCCEEDED" and not artifacts
    saved = client.portal.call(svc.store.get, actor.owner, "runs", snap["runId"])
    assert saved["planning"]["mode"] == "autonomous"
    draft = client.get(path + "/creator-draft").raise_for_status().json()
    assert draft["state"] == "DRAFT" and draft["kind"] == "COMMENT" and len(draft["items"]) == 1
    [receipt] = facts(client, snap)
    assert receipt["id"] == draft["basis"]["videoEvidenceId"] and receipt["runId"] == snap["runId"]
    clip = receipt["videoContent"]
    assert (
        (clip["startMs"], clip["endMs"]) == (0, 1) and clip["sampledAtMs"] == [0] and not clip["transcript"]
    )
    assert observer.frames == [0] and not observer.media and not observer.snapshots
    assert "首帧" in snap["answer"]["text"]
    return dict(
        status=snap["status"],
        state=draft["state"],
        count=len(draft["items"]),
        calls=transport.calls.copy(),
        frameMs=observer.frames.copy(),
        mediaReads=0,
        snapshotExports=0,
    )


def renew(client, svc, actor, observer, transport, site, redis, password, owner):
    """Expire the real website JWT after the paid result was staged. Never fake an auth response."""
    original = svc.check_meta
    expired = False

    async def expire_at_delivery(p, meta):
        nonlocal expired
        if not expired and meta.get("feedbackRunId"):
            expired = True
            redis.expire_session(43)
        await original(p, meta)

    def submit():
        return client.post(
            BASE + "/runs", json={"message": CASES["both"]}, headers={"Idempotency-Key": "a4-renew"}
        ).raise_for_status()

    observer.snapshots.clear()
    transport.calls.clear()
    with patch.object(svc, "check_meta", expire_at_delivery):
        created = submit()
        rid = created.json()["runId"]
        path = created.headers["location"]
        deadline = time.monotonic() + 60
        while True:
            row = client.portal.call(svc.store.get, actor.owner, "runs", rid)
            if row.get("phase") == "waiting_auth":
                break
            if (
                row["snapshot"]["status"] in ("FAILED", "SUCCEEDED", "NEEDS_INPUT")
                or time.monotonic() > deadline
            ):
                raise RuntimeError("Expected a real session-expiry pause")
            time.sleep(0.1)
    assert expired and row["snapshot"]["status"] == "WAITING_OPERATION" and row["authGeneration"] == 1
    pending = client.portal.call(svc.store.get, actor.owner, "pending_delivery", rid)
    assert pending and not row["snapshot"]["answer"]
    assert client.post(path + "/analysis/resume").status_code == 401
    before = transport.calls.copy()
    time.sleep(1.1)
    fresh = check.login(site, 43, password)
    redis.verify_session(43, fresh)
    assert fresh != owner
    owner.update(fresh)
    observer.tokens.add(owner["Authorization"])
    client.headers.update(owner)
    resume = client.post(path + "/analysis/resume").raise_for_status().json()
    assert resume == {"status": "RESUMED", "job_id": rid}
    _, snap, artifacts = terminal(client, created)
    assert snap["status"] == "SUCCEEDED" and len(artifacts) == 1
    assert submit().json()["runId"] == rid
    saved = client.portal.call(svc.store.get, actor.owner, "runs", rid)
    assert saved["authGeneration"] == 1 and saved["planning"]["mode"] == "autonomous"
    assert not client.portal.call(svc.store.get, actor.owner, "pending_delivery", rid)
    assert transport.calls == before and before.count("plan_v1") == len(observer.snapshots) == 1
    assert snap["totalModelCalls"] == len(before)
    return dict(
        paused="WAITING_OPERATION",
        authGeneration=1,
        expiredJWT=401,
        renewal=resume["status"],
        status=snap["status"],
        replaySameRun=True,
        snapshotExports=1,
        artifacts=len(artifacts),
        calls=before,
        additionalModelCalls=0,
    )


def turn(client, case, observer, oracle, today, version, session, transport):
    observer.snapshots.clear()
    observer.media.clear()
    if transport:
        transport.calls.clear()
    body = {"message": CASES[case]}
    if case == "history":
        body["sessionId"] = session["sid"]
    created = client.post(BASE + "/runs", json=body, headers={"Idempotency-Key": "a4-a5-" + case})
    assert created.status_code == 202, (case, created.status_code)
    path, snap, artifacts = terminal(client, created)
    rid = snap["runId"]
    selected = sources(case)
    expected = {k: v for k, v in oracle.items() if v[0] in selected}
    logs = exports(observer.snapshots, selected, expected, today)
    checks = dict(
        delivery=snap["status"] == "SUCCEEDED",
        snapshot=len(logs) == int(bool(selected))
        and all(
            item["http"] == 200 and item["scope"] and item["receipt"] and item["originals"] for item in logs
        ),
    )
    row = dict(
        case=case,
        status=snap["status"],
        error=snap.get("errorCode"),
        expectedSources=selected,
        expectedRows=len(expected),
        snapshots=logs,
        mediaMs=observer.media.copy(),
        artifacts=len(artifacts),
        checks=checks,
    )
    if transport:
        svc = client.app.state.service
        actor = client.portal.call(svc.bridge.principal, client.headers["Authorization"].split()[1])
        saved = client.portal.call(svc.store.get, actor.owner, "runs", rid)
        row.update(
            planning=saved["planning"]["mode"],
            intent=saved["planning"]["intent"],
            calls=transport.calls.copy(),
        )
        assert saved["snapshot"]["executionPolicy"]["semanticsVersion"] == AUTONOMOUS_VERSION
        checks["planning"] = row["planning"] == "autonomous" and transport.calls.count("plan_v1") == 1
    routes = {"run": path}
    evidence = {r["id"]: r for r in facts(client, snap)}
    for i, (eid, r) in enumerate(evidence.items()):
        assert r["runId"] == rid
        routes["evidence" + str(i)] = path + "/evidence/" + eid
    feedback = next((r for r in evidence.values() if r.get("feedback")), None)
    if case == "comments":
        session.update(
            sid=snap["sessionId"], run=rid, evidence=feedback, artifact=artifacts[0] if artifacts else None
        )
    if selected and checks["delivery"]:
        checks["receipt"] = bool(feedback)
        if feedback:
            proof = feedback["feedback"]
            checks["receipt"] = scope_matches(proof["request"], selected, today) and counts_match(
                proof, expected
            )
            if transport:
                checks["quotes"] = not proof["demo"] and links_match(proof["topics"], expected)
                if not case.endswith("Preview"):
                    checks["range"] = all(
                        proof["request"][k] in snap["answer"]["text"] for k in ("start", "end")
                    )
    if artifacts and feedback:
        row["report"] = report(
            client,
            path,
            artifacts[0],
            feedback["feedback"],
            case,
            selected,
            expected,
            today,
            version,
            routes,
            python=bool(transport),
        )
    if case.endswith("Preview"):
        routes["preview"] = path + "/creator-draft"
        response = client.get(routes["preview"])
        row["previewHttp"] = response.status_code
        checks["preview"] = response.status_code == 200 and not artifacts
        if checks["preview"]:
            draft = response.json()
            assert draft["runId"] == rid
            row["preview"] = preview(
                draft, evidence, case, version, expected, None if transport else observer.read_topics
            )
            checks["preview"] = all(row["preview"]["checks"].values())
    elif case == "history":
        lookup = next((r["lookup"]["data"] for r in evidence.values() if r.get("lookup")), None)
        checks["history"] = bool(
            not artifacts
            and lookup
            and lookup.get("historical")
            and lookup["source_run_id"] == session["run"]
            and lookup["source_evidence_id"] == session["evidence"]["id"]
            and lookup["artifact_id"] == session["artifact"]["artifact_id"]
            and lookup["request"] == session["evidence"]["feedback"]["request"]
        )
    elif case == "quick":
        checks["analysisOnly"] = not artifacts
    else:
        checks["report"] = len(artifacts) == 1 and "report" in row and all(row["report"]["checks"].values())
    print(case, row["status"], row["error"], checks, row.get("report"), flush=True)
    return row, routes


def source(site, owner):
    url = site + "/internal/agent/video-source"
    obj = (
        httpx.get(url, params={"videoId": "1004"}, headers=owner, timeout=30, trust_env=False)
        .raise_for_status()
        .json()
    )
    assert int(obj["durationMs"]) == 8000
    return obj["sourceVersion"]


def evaluate(client, name, observer, site, sql, owner, other, today, oracle, objects, cases, transport=None):
    version = source(site, owner)
    rows = []
    endpoints = {}
    session = {}
    for case in cases:
        row, routes = turn(client, case, observer, oracle, today, version, session, transport)
        endpoints[case] = routes
        rows.append(row)

    def inspect(key, status, headers=None, *, versioned=False):
        for row in rows:
            case = row["case"]
            if versioned and case not in ("grounded", "commentPreview", "bulletPreview", "danmakuPreview"):
                continue
            if versioned and row["status"] != "SUCCEEDED":
                continue
            statuses = {
                label: client.get(url, headers=headers).status_code for label, url in endpoints[case].items()
            }
            row[key] = statuses
            row["checks"][key] = all(code == status for code in statuses.values())

    inspect("otherAccount", 404, other)
    sql("UPDATE video SET is_delete=1 WHERE video_id=1004;")
    try:
        inspect("withdrawn", 403)
    finally:
        sql("UPDATE video SET is_delete=0 WHERE video_id=1004;")
    objects.upload(reverse=True)
    try:
        assert source(site, owner) != version
        inspect("objectChanged", 409, versioned=True)
    finally:
        objects.upload()
    for row in rows:
        row["passed"] = all(row["checks"].values())
    passed = sum(row["passed"] for row in rows)
    print(name, passed, "/", len(rows))
    return dict(passed=passed, total=len(rows), turns=rows)


def compare(args, work):
    java = check.compile_site(args.jdk_home, work)
    with (
        SessionRedis(args.redis_server, work, check.unused_port()) as redis,
        media_probe.media(work, args.minio_server, args.ffmpeg, check.unused_port(), duration=8) as objects,
        check.mysql(args.mysql_home, work, objects.env["SITE_PROCESSOR_PASSWORD"]) as (port, reader, sql),
        check.website(java, work, port, reader, sql, redis, objects) as (site, password),
    ):
        today = seed(sql, objects.env["SITE_MEDIA_BUCKET"])
        owner, other = [check.login(site, uid, password) for uid in (43, 88)]
        redis.verify_session(43, owner)
        redis.verify_session(88, other)
        oracle = originals(sql, today)
        totals = "SELECT (SELECT COUNT(*) FROM comment),(SELECT COUNT(*) FROM bullet);"
        initial = sql(totals)
        result = dict(
            mode="site-business",
            synthetic=True,
            mysql=sql("SELECT @@version;"),
            redis=next(
                line.split(":", 1)[1]
                for line in redis.command("INFO", "server").splitlines()
                if line.startswith("redis_version:")
            ),
            sql=dict(
                comments=sum(v[0] == "COMMENT" for v in oracle.values()),
                danmakuPlaybackMs=sorted(v[-1] for v in oracle.values() if v[-1] is not None),
                clipMs=[2000, 6000],
                timezone="Asia/Shanghai",
            ),
            pythonModel="MockStrongModel",
            vision=media_probe.MODEL,
            day=str(today - timedelta(days=1)),
            javaProfiles=["demo", "business"],
            jar_sha256=hashlib.sha256(args.jar.read_bytes()).hexdigest(),
            policy=AUTONOMOUS_VERSION,
        )
        calls, key = [], secrets.token_hex(32)
        cases = (
            [case for case in CASES if case.endswith("Preview")]
            if args.draft_tools
            else [case for case in CASES if case != "bulletPreview"]
        )
        for name in ("java", "python") if args.draft_tools else ("python", "java"):
            observer = Relay(site, owner, other)
            with media_probe.serving(observer.app) as relay:
                bridge = relay + "/api"
                if name == "java":
                    script_calls = []
                    if args.draft_tools:
                        result["javaProfiles"].append("deepseek")
                        result["javaRuleOnly"] = True
                        result["javaLoopbackCalls"] = script_calls
                    with (
                        (
                            java_draft_model.scripted(args, work, bridge, script_calls, observer.read_topics)
                            if args.draft_tools
                            else compare_agents.agent(args, work, bridge)
                        ) as url,
                        httpx.Client(base_url=url, headers=owner, timeout=90, trust_env=False) as j,
                    ):
                        result[name] = evaluate(
                            j, name, observer, site, sql, owner, other, today, oracle, objects, cases
                        )
                else:
                    with (
                        media_probe.serving(media_probe.vision(key, calls)) as vision,
                        patch.dict(
                            os.environ,
                            ECHO_VIDEO_BASE_URL=vision + "/v1",
                            ECHO_VIDEO_MODEL=media_probe.MODEL,
                            ECHO_VIDEO_API_KEY=key,
                        ),
                    ):
                        config = Settings(
                            bridge_url=bridge,
                            model_url=MODEL,
                            model_name="mock-strong-v1",
                            model_token="offline",
                            model_first=True,
                            model_guided=True,
                            model_structured=True,
                            autonomous=True,
                        )
                        assert not config.allow_publish
                        transport = Transport(bridge, vision, key)
                        with TestClient(build_app(config, transport), headers=owner) as py:
                            result[name] = evaluate(
                                py,
                                name,
                                observer,
                                site,
                                sql,
                                owner,
                                other,
                                today,
                                oracle,
                                objects,
                                cases,
                                transport,
                            )
                            svc = py.app.state.service
                            actor = py.portal.call(svc.bridge.principal, owner["Authorization"].split()[1])
                            if args.draft_tools:
                                result[name]["openingFrame"] = opening_frame(
                                    py, observer, transport, svc, actor
                                )
                            else:
                                result[name]["renewal"] = renew(
                                    py, svc, actor, observer, transport, site, redis, password, owner
                                )
                            result[name]["visionCalls"] = len(calls)
                            assert calls
            observer.safety()
            assert sql(totals) == initial and originals(sql, today) == oracle
            result[name].update(
                publicationCalls=observer.published, rejectedCalls=observer.rejected, sqlUnchanged=True
            )
        assert datetime.now(SHANGHAI).date() == today
        raw = json.dumps(result, ensure_ascii=False)
        assert not any(
            v in raw
            for v in [
                reader,
                password,
                key,
                redis.password,
                *[x["Authorization"].split()[1] for x in (owner, other)],
            ]
        )
        return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--draft-tools", action="store_true")
    keys = ("jdk-home", "mysql-home", "redis-server", "jar", "ffmpeg", "minio-server")
    for key in (*keys, "output"):
        cli.add_argument("--" + key, required=True, type=Path)
    args = cli.parse_args()
    if not __debug__ or args.output.exists() or args.output.is_symlink():
        cli.error("Run without -O and choose a new output path")
    for key in keys:
        attr = key.replace("-", "_")
        setattr(args, attr, getattr(args, attr).resolve(strict=True))
    for key in list(os.environ):
        if key.startswith(("ECHO_", "MYSQL", "SPRING_", "AGENT_", "SITE_", "REDIS")) or key.lower().endswith(
            "_proxy"
        ):
            del os.environ[key]
    with tempfile.TemporaryDirectory(prefix="a4a5-") as tmp:
        report = compare(args, Path(tmp).resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
        output.write("\n")
    return int(report["python"]["passed"] != report["python"]["total"])


if __name__ == "__main__":
    raise SystemExit(main())
