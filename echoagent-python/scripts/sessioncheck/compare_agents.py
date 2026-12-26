"""Run both agents against the same disposable password login, SQL data and read-only HTTP bridge."""

import argparse
import hashlib
import json
import os
import sys
import tempfile
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from check_rollout import serve
from compare_demo import BASE, facts, terminal
from sessioncheck import check, daily_probe
from sessioncheck.media_probe import serving
from sessioncheck.redis_probe import SessionRedis

from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings

GROUPS = {
    "follow": daily_probe.GROUPS["A1"],
    "switch": daily_probe.GROUPS["A2"],
    "direct": (("查询视频1002昨天的弹幕数", 1002, (1,)),),
    "pair": (("对比视频1002昨天和前天的弹幕数。", 1002, (1, 2)),),
    "order": (("把视频1002前天、昨天两天的弹幕数按这个顺序列给我。", 1002, (2, 1)),),
    "zero": (("查询视频1001大前天的弹幕数", 1001, (3,)),),
    "denied": (("统计视频2001前天的弹幕数量。", 2001, ()),),
}


def agent(args, work, bridge):
    root = args.jdk_home
    port = check.unused_port()
    cmd = [
        root / "bin/java",
        f"-Djava.io.tmpdir={work}",
        f"-Duser.home={work}",
        "-Dfile.encoding=UTF-8",
        "-XX:TieredStopAtLevel=1",
        "-XX:ActiveProcessorCount=2",
        "-jar",
        args.jar,
        "--spring.profiles.active=demo,business",
        "--server.address=127.0.0.1",
        f"--server.port={port}",
    ]
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
    env.update(BUSINESS_BASE_URL=bridge, TEMP=str(work), TMP=str(work))
    return serve("java", work, cmd, env, port, "/actuator/health/readiness")


def observer(site, owner, other, reads, grants, rejected, *, catalog=None):
    """Record only authorized synthetic target IDs, days and metric reads. Never expose credentials."""

    @asynccontextmanager
    async def lifespan(app):
        async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
            app.state.client = client
            yield

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan)
    safe = {"principal": "GET", "metrics": "GET", "authorize": "POST", "authorize-readable": "POST"}
    if catalog is not None:
        safe["my-videos"] = "GET"

    @app.api_route("/api/internal/agent/{name:path}", methods=["GET", "POST"])
    async def relay(name: str, request: Request):
        auth = request.headers.get("authorization")
        if safe.get(name) != request.method or auth not in (owner["Authorization"], other["Authorization"]):
            rejected.append("unexpected bridge request")
            return Response(status_code=403)
        payload = await request.body()
        params = request.query_params
        if name == "my-videos":
            if auth != owner["Authorization"] or reads:
                rejected.append("unexpected catalog request")
                return Response(status_code=403)
            assert len(params.multi_items()) == 3 and set(params) == {"query", "offset", "limit"}
            assert params["query"] and params["offset"] == "0" and params["limit"] == "10"
        if name == "metrics":
            assert params["metric"] == "bullet_count" and auth == owner["Authorization"]
            assert date.fromisoformat(params["date"]).isoformat() == params["date"]
            reads.append([int(params["videoId"]), params["date"]])
        result = await app.state.client.request(
            request.method,
            site + "/internal/agent/" + name,
            params=params,
            content=payload,
            headers={"Authorization": auth, "Content-Type": "application/json"},
        )
        if name == "authorize" and auth == owner["Authorization"] and result.status_code == 200:
            allowed = set(map(int, result.json()["videoIds"]))
            grants.update((int(v), int(v) in allowed) for v in json.loads(payload)["videoIds"])
        if name == "my-videos":
            assert result.status_code == 200
            page = result.json()
            ids = sorted(int(item["videoId"]) for item in page["items"])
            assert page["hasMore"] is False and int(page["nextOffset"]) == len(ids)
            catalog.append(dict(query=params["query"], ids=ids))
            grants.clear()  # The subsequent metric needs a creator check after this page.
        if result.status_code >= 500:
            rejected.append("bridge unavailable")
        return Response(result.content, status_code=result.status_code, media_type="application/json")

    return app


def metric(receipt, run_id):
    data = receipt["data"]
    assert receipt["runId"] == run_id
    assert data["demo"] is False and data["complete"] is True
    assert data["timezone"] == "Asia/Shanghai" and data["metric"] == "bullet_count"
    assert data["source"] == "mysql:bullet:retained-persisted-v1"
    assert str(data["videoId"]).isdigit() and str(data["value"]).isdigit()
    assert date.fromisoformat(data["date"]).isoformat() == data["date"]
    return [int(data["videoId"]), data["date"], int(data["value"])]


def score(row, video, expected, ordered):
    if not expected:
        return (
            row["status"] == "FAILED"
            and row["error"] == "FORBIDDEN"
            and not (row["observed"] or row["reads"] or row["answer"])
            and [video, False] in row["creator"]
        )
    return (
        row["status"] == "SUCCEEDED"
        and not row["error"]
        and row["answer"]
        and [video, True] in row["creator"]
        and sorted(row["reads"]) == sorted(item[:2] for item in expected)
        and sorted(row["observed"]) == sorted(expected)
        and (not ordered or row["observed"] == expected)
    )


def evaluate(client, other, today, days, counts, reads, grants):
    rows = []
    for group, questions in GROUPS.items():
        session = None
        for index, (message, video, offsets) in enumerate(questions, 1):
            reads.clear()
            grants.clear()
            body = {"message": message}
            if session:
                body["sessionId"] = session
            created = client.post(BASE + "/runs", json=body)
            assert created.status_code == 202, (group, index, created.status_code)
            snap, events = terminal(client, created)
            assert snap["turnSeq"] == index and (not session or session == snap["sessionId"])
            session = snap["sessionId"]
            assert datetime.fromisoformat(snap["createdAt"]).astimezone(SHANGHAI).date() == today
            receipts = facts(client, snap)
            observed = [metric(r, snap["runId"]) for r in receipts]
            assert [r["id"] for r in receipts] == (snap.get("answer") or {}).get("evidenceIds", [])
            assert client.get(created.headers["location"], headers=other).status_code == 404
            expected = [[video, days[n - 1], counts[video][n - 1]] for n in offsets]
            row = dict(
                case=f"{group}.{index}",
                question=message,
                status=snap["status"],
                error=snap["errorCode"],
                answer=bool(snap.get("answer") or {"ANSWER", "TEXT_DELTA"}.intersection(events)),
                observed=observed,
                expected=expected,
                reads=reads.copy(),
                creator=[list(g) for g in sorted(grants)],
                events=len(events),
            )
            row["passed"] = score(row, video, expected, group == "order")
            print(group, index, row["status"], row["error"], row["observed"], row["passed"], flush=True)
            rows.append(row)
    return dict(passed=sum(r["passed"] for r in rows), total=len(rows), turns=rows)


def compare(args, work):
    java = check.compile_site(args.jdk_home, work)
    with (
        SessionRedis(args.redis_server, work, check.unused_port()) as redis,
        check.mysql(args.mysql_home, work) as (port, reader, sql),
        check.website(java, work, port, reader, sql, redis) as (site, password),
    ):
        today, days, counts = daily_probe.fixture(sql)
        owner, other = [check.login(site, uid, password) for uid in (43, 88)]
        redis.verify_session(43, owner)
        redis.verify_session(88, other)
        reads, grants, rejected = [], set(), []
        result = dict(
            mode="site-business",
            javaProfiles=["demo", "business"],
            sessions="redis",
            synthetic=True,
            days=days,
            sql_counts=counts,
            jar_sha256=hashlib.sha256(args.jar.read_bytes()).hexdigest(),
        )
        with serving(observer(site, owner, other, reads, grants, rejected)) as relay:
            bridge = relay + "/api"
            config = Settings(bridge_url=bridge)
            assert not config.model_url and not config.allow_publish
            with (
                agent(args, work, bridge) as url,
                httpx.Client(base_url=url, headers=owner, timeout=90, trust_env=False) as j,
                TestClient(build_app(config), headers=owner) as py,
            ):
                for name, client in (("java", j), ("python", py)):
                    print(name)
                    result[name] = evaluate(client, other, today, days, counts, reads, grants)
                    assert not rejected, rejected
                    assert result[name]["turns"][0]["passed"], "Mandatory website metric read failed"
        assert datetime.now(SHANGHAI).date() == today
        raw = json.dumps(result, ensure_ascii=False)
        assert not any(
            value in raw
            for value in (
                owner["Authorization"].removeprefix("Bearer "),
                other["Authorization"].removeprefix("Bearer "),
                password,
                reader,
                redis.password,
            )
        ), "Credentials in report"
        return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("jdk-home", "mysql-home", "redis-server", "jar", "output"):
        cli.add_argument("--" + key, required=True, type=Path)
    args = cli.parse_args()
    if not __debug__ or args.output.exists() or args.output.is_symlink():
        cli.error("Run without -O and choose a new output path")
    for key in ("jdk_home", "mysql_home", "redis_server", "jar"):
        setattr(args, key, getattr(args, key).resolve(strict=True))
    for key in list(os.environ):
        if key.startswith(("ECHO_", "MYSQL", "SPRING_", "AGENT_", "SITE_", "REDIS")) or key.lower().endswith(
            "_proxy"
        ):
            del os.environ[key]
    with tempfile.TemporaryDirectory(prefix="dual-agents-") as tmp:
        report = compare(args, Path(tmp).resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
        output.write("\n")
    for name in ("java", "python"):
        print(name, report[name]["passed"], "/", report[name]["total"])
    # Preserve historical Java discrepancies for comparison; gate the target implementation.
    return int(report["python"]["passed"] != report["python"]["total"])


if __name__ == "__main__":
    raise SystemExit(main())
