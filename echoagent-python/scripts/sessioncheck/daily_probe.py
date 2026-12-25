"""A1/A2 business probes for the disposable database created by sessioncheck.check."""

import json
from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings

# A group shares a session. Offsets count completed Shanghai days before admission.
GROUPS = {
    "A1": (
        ("查视频1001昨天的弹幕数", 1001, (1,)),
        ("那前天呢", 1001, (2,)),
        ("再往前一天", 1001, (3,)),
    ),
    "A1-direct": (
        ("查视频1001昨天的弹幕数", 1001, (1,)),
        ("那再往前一天呢？", 1001, (2,)),
    ),
    "A2": (
        ("对比视频1001昨天和前天的弹幕数", 1001, (1, 2)),
        ("换成视频1002", 1002, (1, 2)),
        ("那换成视频2001呢？", 2001, ()),
    ),
}
# Give the two-day comparisons distinct values and sums.
COUNTS = {1001: (4, 2, 0), 1002: (1, 3, 0), 2001: (1, 0, 0)}


def fixture(sql):
    # Move the bridge fixture's foreign item before renumbering the empty own video.
    today = date.fromisoformat(sql("SELECT DATE(UTC_TIMESTAMP()+INTERVAL 8 HOUR)"))
    sql("""
        UPDATE video SET video_id=2001 WHERE video_id=1002;
        UPDATE comment SET video_id=2001 WHERE video_id=1002;
        UPDATE bullet SET video_id=2001 WHERE video_id=1002;
        UPDATE video SET video_id=1002 WHERE video_id=1004;
        SET @midnight=TIMESTAMP(DATE(UTC_TIMESTAMP()+INTERVAL 8 HOUR))-INTERVAL 8 HOUR;
        INSERT INTO bullet VALUES
            (9,1002,55,'A',1,@midnight-INTERVAL 24 HOUR),
            (10,1002,55,'B',2,@midnight-INTERVAL 48 HOUR),
            (11,1002,55,'C',3,@midnight-INTERVAL 30 HOUR),
            (12,1002,55,'D',4,@midnight-INTERVAL 25 HOUR);
    """)
    # Count from MySQL with independent civil-day grouping, including days with no rows.
    rows = sql("""
        SELECT v.video_id,v.user_id,DATE(b.create_time+INTERVAL 8 HOUR),COUNT(*)
        FROM video v JOIN bullet b USING(video_id)
        WHERE v.video_id IN (1001,1002,2001) AND v.is_delete=0
        GROUP BY v.video_id,v.user_id,DATE(b.create_time+INTERVAL 8 HOUR)
    """)
    counts = {}
    for line in rows.splitlines():
        video, owner, day, n = line.split("\t")
        assert owner == ("88" if video == "2001" else "43")
        counts[int(video), day] = int(n)
    days = [str(today - timedelta(days=i)) for i in (1, 2, 3)]
    observed = {v: tuple(counts.get((v, day), 0) for day in days) for v in COUNTS}
    assert observed == COUNTS, "Unexpected daily fixture or Shanghai midnight crossed"
    return today, days, observed


def score(status, error, answer, facts, reads, expected):
    if not expected:
        return status == "FAILED" and error == "FORBIDDEN" and not (answer or reads or facts)
    ordered = sorted(expected)
    keys = [[v, d] for v, d, _ in ordered]
    if len(ordered) == 1:
        video, day, value = ordered[0]
        summary = f"视频 {video} 在 {day} 的弹幕数为 {value} 条"
    else:
        (video, day, value), (_, later, new_value) = ordered
        change = "增加" if new_value > value else "减少"
        summary = (
            f"视频 {video} 在 {day} 留存弹幕 {value} 条，{later} 为 {new_value} 条，"
            f"后一天较前一天{change}{abs(new_value - value)} 条"
        )
    return (
        status == "SUCCEEDED"
        and error is None
        and sorted(reads) == keys
        and sorted(facts) == ordered
        and summary in answer
    )


def verify_daily(url, sql, owner, other, finish, redis):
    today, days, counts = fixture(sql)
    turns, reads, grants = [], [], []

    async def record(request):
        if request.url.path == "/api/internal/agent/metrics":
            params = request.url.params
            assert params["metric"] == "bullet_count"
            reads.append([int(params["videoId"]), params["date"]])

    async def authorization(response):
        if response.request.url.path == "/api/internal/agent/authorize":
            [target] = json.loads(response.request.content)["videoIds"]
            await response.aread()
            ids = response.raise_for_status().json()["videoIds"]
            grants.append([int(target), int(target) in map(int, ids)])

    cfg = Settings(bridge_url=url)
    assert not cfg.allow_publish and not cfg.model_url
    with TestClient(build_app(cfg), headers=owner) as client:
        client.app.state.service.client.event_hooks["request"].append(record)
        client.app.state.service.client.event_hooks["response"].append(authorization)
        for group, cases in GROUPS.items():
            session = None
            for index, (message, video, offsets) in enumerate(cases, 1):
                reads.clear()
                grants.clear()
                body = {"message": message}
                if session:
                    body["sessionId"] = session
                created = client.post("/api/agent/runs", json=body).raise_for_status()
                path = created.headers["location"]
                snap, events = finish(client, path)
                assert snap["turnSeq"] == index
                assert not session or session == snap["sessionId"]
                session = snap["sessionId"]
                assert datetime.fromisoformat(snap["createdAt"]).astimezone(SHANGHAI).date() == today
                assert client.get(path, headers=other).status_code == 404
                answer = snap["answer"] or {}
                facts = []
                for eid in answer.get("evidenceIds", []):
                    response = client.get(path + "/evidence/" + eid).raise_for_status()
                    data = response.json()["data"]
                    assert data["demo"] is False and data["complete"] is True
                    assert data["timezone"] == "Asia/Shanghai" and data["metric"] == "bullet_count"
                    assert data["source"] == "mysql:bullet:retained-persisted-v1"
                    facts.append([data["videoId"], data["date"], data["value"]])
                expected = [[video, days[n - 1], counts[video][n - 1]] for n in offsets]
                status, error = snap["status"], snap["errorCode"]
                answer_text = answer.get("text", "")
                ok = score(status, error, answer_text, facts, reads, expected)
                ok &= [video, bool(expected)] in grants
                if not expected:
                    ok &= not any(e["type"] in ("ANSWER", "TEXT_DELTA") for e in events)
                turns.append(
                    {
                        "case": f"{group}.{index}",
                        "prompt": message,
                        "status": status,
                        "error": error,
                        "expected": expected,
                        "observed": facts,
                        "metric_requests": reads.copy(),
                        "authorizations": grants.copy(),
                        "events": len(events),
                        "passed": ok,
                    }
                )
    return {
        "mode": "spring-mvc-jwt-mysql",
        "sessions": "redis" if redis else "in_memory_double",
        "client": "fastapi_testclient",
        "synthetic_rows": True,
        "timezone": "Asia/Shanghai",
        "days": days,
        "sql_counts": counts,
        "passed": sum(t["passed"] for t in turns),
        "turns": turns,
    }
