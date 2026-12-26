"""R11. Real Spring/JWT/SQL bridges, 2 API + 2 worker processes, mTLS and Redis."""

import argparse
import asyncio
import json
import re
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path
from uuid import UUID

import httpx
from multiprocess_check import BASE, QUERY, REPORT, Probe, frames, post, replay, verify, wait_until
from multiprocess_scale import private_mysql
from multiprocess_site_setup import certificates, observer, processes, scan, verify_hints
from sessioncheck import check, daily_probe
from sessioncheck.compare_reports_drafts import matches
from sessioncheck.redis_probe import SessionRedis

from echoagent.business import SHANGHAI


def originals(sql, today):
    # Independent civil-day boundaries for DATETIME comments and UTC TIMESTAMP bullets.
    rows = sql(f"""
        SET @end=TIMESTAMP('{today}');
        SET @lower=@end-INTERVAL 1 DAY;
        SELECT CONCAT('C:',comment_id),'COMMENT',content,create_time,NULL
          FROM comment WHERE video_id=1001 AND create_time>=@lower AND create_time<@end
        UNION ALL
        SELECT CONCAT('D:',bullet_id),'DANMAKU',content,create_time+INTERVAL 8 HOUR,
          IF(playback_time>=0 AND playback_time<60,ROUND(playback_time*1000),NULL)
          FROM bullet WHERE video_id=1001 AND create_time>=@lower-INTERVAL 8 HOUR
          AND create_time<@end-INTERVAL 8 HOUR;
    """)
    result = {}
    for line in rows.splitlines():
        key, source, text, sent, position = line.split("\t")
        when = datetime.fromisoformat(sent).replace(tzinfo=SHANGHAI)
        text = text.replace("13800000000", "[phone]").replace("demo@example.com", "[email]")
        result[key] = source, text, when, None if position == "NULL" else int(position)
    assert len(result) == 9 and sum(v[0] == "COMMENT" for v in result.values()) == 5
    return result


def route_only(route):
    return (
        isinstance(route, dict)
        and route.keys() == {"ref", "kind", "port"}
        and route["kind"] == "run"
        and type(route["port"]) is int
        and 1024 <= route["port"] <= 65535
        and isinstance(route["ref"], str)
        and bool(re.fullmatch(r"[a-f0-9]{64}", route["ref"]))
    )


class Users:
    def __init__(self, site, password, redis):
        self.site, self.password, self.redis = site, password, redis
        self.secrets = [password, redis.password]
        self.other = self.login(88)
        self.owner = self.login(43)

    def login(self, uid):
        headers = check.login(self.site, uid, self.password)
        token = headers["Authorization"].removeprefix("Bearer ")
        if token in self.secrets or token.count(".") != 2:
            raise AssertionError("Expected a newly issued JWT")
        self.secrets.append(token)
        self.redis.verify_session(uid, headers)
        return headers

    def logout(self, uid):
        headers = self.owner if uid == 43 else self.other
        httpx.get(
            self.site + "/user/logout", params={"userId": uid}, headers=headers, trust_env=False
        ).raise_for_status()
        assert self.redis.command("PTTL", str(uid)) == "-2"

    async def refresh(self, a, b):
        await asyncio.sleep(1.1)  # Java tokens issued within one second may be identical.
        self.owner = self.login(43)
        for client in (a, b):
            client.headers.update(self.owner)


class SiteProbe(Probe):
    def log(self, label):
        path = self.root / f"{label}.jsonl"
        return (
            [json.loads(line) for line in path.read_text(encoding="ascii").splitlines()]
            if path.exists()
            else []
        )

    def document(self, namespace, rid):
        assert namespace in {"feedback_jobs", "pending_delivery", "worker_routes"}
        value = self.sql(
            f"SELECT body FROM echo_documents_v1 WHERE name='{UUID(rid)}' AND namespace='{namespace}'"
        )
        return json.loads(value) if value else None

    def run_row(self, rid):
        return json.loads(self.sql(f"SELECT body FROM echo_runs_v2 WHERE run_id='{UUID(rid)}'"))

    def queue_state(self, rid):
        rows = self.sql(
            "SELECT q.queue FROM echo_due_queue_v2 q JOIN echo_runs_v2 r "
            "ON q.owner=r.owner AND q.item_id=r.run_id "
            f"WHERE r.run_id='{UUID(rid)}' AND q.queue IN ('active','run_ready') "
            "AND ((q.queue='active' AND q.due_at_us > 0) OR (q.queue='run_ready' AND q.due_at_us=0)) "
            "ORDER BY q.queue"
        )
        return rows.splitlines()

    async def realtime_read(self, key, body, users, duplicate=False):
        gate = self.root / "hold-run"
        gate.touch()
        if duplicate:
            rid, other = await asyncio.gather(post(self.a, key, body), post(self.b, key, body))
            assert rid == other and self.sql("SELECT COUNT(*) FROM echo_runs_v2") == "1"
            conflict = await self.b.post(BASE, headers={"Idempotency-Key": key}, json=REPORT)
            assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
        else:
            rid = await post(self.a, key, body)
        assert (await self.lease(rid))[0] == "worker1"
        assert route_only(self.document("worker_routes", rid))
        if duplicate:
            scan(self.sql, users.secrets)
        if key == "metric-2":
            (self.root / f"replay-{rid}").touch()
        async with self.b.stream("GET", f"{BASE}/{rid}/events") as response:
            stream = frames(response)
            first = await anext(stream)
            assert first["sequence"] == 1 and first["data"]["stage"] == "queued"

            def hints(n):
                return int((self.root / f"read-{rid}-{n}.json").read_text(encoding="ascii"))

            initial = hints(1)
            start = time.perf_counter()
            gate.unlink()
            second = await anext(stream)
            delay = round((time.perf_counter() - start) * 1000, 3)
            events = [first, second] + [row async for row in stream]
            notified = hints(len(events)) - initial
        result = verify(self.sql, rid, events)
        assert notified > 0 and delay < 4500
        assert await replay(self.a, rid, 1) == events[1:]
        issuers = [label for label in ("api1", "api2") for e in self.log(label) if e.get("issued") == rid]
        assert len(issuers) == 1 and (duplicate or issuers == ["api1"])
        assert [e["fence"] for e in self.log("worker1") if e.get("accepted") == rid] == [1]
        return (
            rid,
            events,
            dict(
                **result,
                issuer=issuers[0],
                worker="worker1",
                redis_hints=notified,
                release_to_next_ms=delay,
                replayed=len(events) - 1,
            ),
        )

    async def evidence(self, rid):
        path = f"{BASE}/{rid}"
        snap = (await self.b.get(path)).raise_for_status().json()
        [eid] = snap["answer"]["evidenceIds"]
        evidence = (await self.b.get(path + "/evidence/" + eid)).raise_for_status().json()
        return snap, evidence

    async def metrics(self, days, counts, users):
        results = []
        # A separate idempotency race on a second owned video allows either API to win.
        # Then force all three 1001 probes along API1 -> worker1 -> API2.
        jobs = [
            (1002, days[0], counts[1002][0]),
            *((1001, d, c) for d, c in zip(days, counts[1001], strict=True)),
        ]
        for index, (video, day, count) in enumerate(jobs):
            offset = len(self.log("worker1"))
            body = {"message": f"查询视频{video}在{day}的弹幕数"}
            rid, events, result = await self.realtime_read(
                f"metric-{index}", body, users, duplicate=index == 0
            )
            assert not any(e["type"] == "ARTIFACT_READY" for e in events)
            snap, proof = await self.evidence(rid)
            data = proof["data"]
            assert data["demo"] is False and data["complete"] is True
            assert data["timezone"] == "Asia/Shanghai" and data["metric"] == "bullet_count"
            assert data["source"] == "mysql:bullet:retained-persisted-v1"
            fact = [data["videoId"], data["date"], data["value"]]
            network = self.log("worker1")[offset:]
            reads = [[row["video"], row["day"]] for row in network if row.get("read") == "metrics"]
            if index == 2:
                assert sum(e.get("route") == "principal" for e in network) == 1
                assert sum(e.get("replay_denied") == rid for e in network) == 1
                result.update(same_fence_replay=401, replay_error="AUTH_CONTEXT_EXPIRED", extra_principals=0)
            assert daily_probe.score(
                snap["status"],
                snap["errorCode"],
                snap["answer"]["text"],
                [fact],
                reads,
                [[video, day, count]],
            )
            results.append(
                dict(
                    **result, video=video, day=day, sql=count, observed=data["value"], bridge_calls=len(reads)
                )
            )
        return results

    async def verify_report(self, rid, events, expected):
        assert (await self.lease(rid, "feedback"))[0] == "worker1"
        snap, proof = await self.evidence(rid)
        assert snap["status"] == "SUCCEEDED" and proof["feedback"]["demo"] is False
        counts = proof["feedback"]["counts"]
        assert (counts["comments"], counts["danmaku"]) == (5, 4)
        [url] = [e["data"]["url"] for e in events if e["type"] == "ARTIFACT_READY"]
        assert url.startswith(f"{BASE}/{rid}/reports/")
        html = (await self.b.get(url)).raise_for_status()
        assert html.headers["content-type"].startswith("text/html") and html.content
        report = (await self.b.get(url + "/json")).raise_for_status().json()
        assert matches(report["originalSearchPool"], expected)
        return url

    async def isolation(self, users, site_sql, rid, url):
        path = f"{BASE}/{rid}"
        paths = [path, path + "/events", url, url + "/json"]
        denied = [(await self.b.get(p, headers=users.other)).status_code for p in paths]
        assert denied == [404] * len(paths)
        site_sql("UPDATE video SET is_delete=1 WHERE video_id=1001")
        try:
            revoked = [(await self.a.get(p)).status_code for p in paths]
            assert revoked == [403] * len(paths)
        finally:
            site_sql("UPDATE video SET is_delete=0 WHERE video_id=1001")
        return dict(resources=["run", "events", "html", "json"], cross_account=denied, video_revoked=revoked)

    async def revoke_live(self, users):
        # Invalidate at the website AFTER the worker has completed the real mTLS exchange.
        gate = self.root / "hold-grant"
        gate.touch()
        rid = await post(self.a, "logout", QUERY)
        await wait_until((self.root / f"granted-{rid}").is_file)
        offset = len(self.log("worker1"))
        async with self.b.stream("GET", f"{BASE}/{rid}/events") as response:
            stream = frames(response)
            assert (await anext(stream))["sequence"] == 1
            users.logout(43)
            start = time.perf_counter()
            gate.unlink()
            assert not [x async for x in stream]
            elapsed = round((time.perf_counter() - start) * 1000, 3)
        assert elapsed < 4500 and (await self.b.get(f"{BASE}/{rid}")).status_code == 401
        await wait_until(lambda: self.run_row(rid)["snapshot"]["status"] == "FAILED")
        log = self.log("worker1")[offset:]
        assert not any(e.get("read") for e in log)
        assert any(e.get("http") == 401 for e in log)
        await users.refresh(self.a, self.b)
        result = verify(self.sql, rid, await replay(self.a, rid), "FAILED")
        return dict(
            **result,
            after_mtls=True,
            stream_close_ms=elapsed,
            new_frames=0,
            worker_bridge=401,
            api_read=401,
            metrics=0,
        )

    async def renewal(self, users, body, expected):
        gate = self.root / "hold-delivery"
        gate.touch()
        offset = len(self.log("worker1"))
        rid = await post(self.a, "expiry", body)
        path = f"{BASE}/{rid}/analysis"
        await wait_until((self.root / f"staged-{rid}").is_file)
        manifest = self.document("feedback_jobs", rid)["manifest"]
        assert manifest and self.document("pending_delivery", rid)
        staged = self.queue_state(rid)
        assert staged == ["active", "run_ready"]
        scan(self.sql, users.secrets)
        self.broker.expire_session(43)
        gate.unlink()
        await wait_until(lambda: self.run_row(rid)["phase"] == "waiting_auth")
        paused = self.queue_state(rid)
        assert paused == ["active"]
        assert (await self.b.post(path + "/resume")).status_code == 401
        await users.refresh(self.a, self.b)
        waiting = (await self.b.get(path)).raise_for_status().json()
        assert waiting["phase"] == "WAITING_AUTH" and waiting["job_id"] == rid
        assert self.document("pending_delivery", rid)
        reply = (await self.b.post(path + "/resume")).raise_for_status().json()
        assert reply == dict(status="RESUMED", job_id=rid)
        events = await replay(self.a, rid)
        result = verify(self.sql, rid, events)
        assert self.run_row(rid)["authGeneration"] == 1
        finished = self.queue_state(rid)
        assert not finished
        assert self.document("feedback_jobs", rid)["manifest"] == manifest
        assert not self.document("pending_delivery", rid)
        assert await post(self.b, "expiry", body) == rid
        await self.verify_report(rid, events, expected)
        log = self.log("worker1")[offset:]
        assert sum(e.get("read") == "feedback-snapshot" for e in log) == 1
        assert [e["fence"] for e in log if e.get("accepted") == rid] == [1, 2]
        assert any(e.get("issued") == rid for e in self.log("api2"))
        return dict(
            **result,
            paused=waiting["phase"],
            queue_state=dict(staged=staged, paused=paused, finished=finished),
            expired_resume=401,
            renewed=reply["status"],
            same_job=True,
            authGeneration=1,
            manifest_unchanged=True,
            snapshot_reads=1,
            fence_tokens=[1, 2],
            originals=len(expected),
        )


async def exercise(probe, users, site_sql, fixture):
    today, days, counts = fixture
    expected = originals(site_sql, today)
    body = {"message": f"给视频1001生成{days[0]}的观众反馈报告"}
    await probe.connected()
    (probe.root / "prefer-one").touch()
    async with observer(probe.broker) as hints:
        duplicate, *metrics = await probe.metrics(days, counts, users)
        print("PASS concurrent admission and daily SQL evidence")
        rid, events, report = await probe.realtime_read("report", body, users)
        url = await probe.verify_report(rid, events, expected)
        report.update(comments=5, danmaku=4, originals=len(expected), html=True, json=True)
        isolation = await probe.isolation(users, site_sql, rid, url)
        print("PASS SQL report, cross-account denial and revoked video")
        logout = await probe.revoke_live(users)
        print("PASS website logout during SSE")
        renewal = await probe.renewal(users, body, expected)
        print("PASS expired authorization and cross-API renewal")
        _, cancel = await probe.cancel()
        offset = len(probe.log("worker1"))
        (probe.root / "kill-after-grant").touch()
        takeover = await probe.kill()
        [old] = [e["accepted"] for e in probe.log("worker1")[offset:] if e.get("fence") == 1]
        assert [e["fence"] for e in probe.log("worker2") if e.get("accepted") == old] == [2]
        takeover.update(kill_after_mtls=True, mtls_reissued_to_new_fence=True)
        print("PASS cancellation and worker takeover")
    sql, redis = probe.sql, probe.broker
    keys = [line.split("\t") for line in sql("SELECT owner,run_id FROM echo_runs_v2").splitlines()]
    assert len(keys) == 9
    pending = int(sql("SELECT COUNT(*) FROM echo_due_queue_v2 WHERE queue IN ('active','run_ready')"))
    assert pending == 0
    observed = verify_hints(keys, hints)
    log = [e for label in probe.children for e in probe.log(label)]
    pages = [e for e in log if "page_size" in e]
    assert pages and any(e["after"] > 0 and e["page_size"] for e in pages)
    assert not any(e.get("blocked") or e.get("publish") for e in log)
    assert sum(e.get("read") == "metrics" for e in log) == 4
    assert sum(e.get("read") == "feedback-snapshot" for e in log) == 3
    assert originals(site_sql, today) == expected
    assert (
        site_sql(
            "SELECT COUNT(*) FROM user WHERE user_id IN (43,88) AND password LIKE 'pbkdf2-sha256$600000$%'"
        )
        == "2"
    )
    scanned = dict(agent=scan(sql, users.secrets), website=scan(site_sql, users.secrets))
    assert redis.command("CONFIG", "GET", "save") == "save"
    assert redis.command("CONFIG", "GET", "appendonly").splitlines() == ["appendonly", "no"]
    redis.verify_session(43, users.owner)
    redis.verify_session(88, users.other)
    assert redis.command("DBSIZE") == "2"
    users.logout(43)
    users.logout(88)
    assert redis.command("DBSIZE") == "0"
    return dict(
        idempotency=dict(concurrent_posts=2, accepted_runs=1, conflict=409, query=duplicate),
        metrics=metrics,
        report=report,
        isolation=isolation,
        logout=logout,
        renewal=renewal,
        cancel=cancel,
        takeover=takeover,
        redis_hints=observed,
        pending_run_markers=pending,
        incremental_sse=dict(
            pages=len(pages),
            max_rows=max(e["page_size"] for e in pages),
            event_rows=sum(e["page_size"] for e in pages),
            skipped_prefix_rows=sum(e["after"] for e in pages),
        ),
        publication_calls=0,
        credentials=dict(
            tables_scanned=scanned,
            plaintext_sql_matches=0,
            pbkdf2_accounts=2,
            agent_redis_keys=0,
            website_ttl_plaintext_jwt_keys=2,
            redis_persistence=False,
            keys_after_logout=0,
        ),
    )


async def run(root, db, sql, broker, site_sql, fixture, users, site):
    with processes(root, db, broker, site) as (children, addresses):

        def client(label):
            return httpx.AsyncClient(
                base_url=addresses[label], headers=users.owner, timeout=25, trust_env=False
            )

        async with client("api1") as a, client("api2") as b:
            probe = SiteProbe(root, db, sql, broker, children, a, b)
            return await exercise(probe, users, site_sql, fixture)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("jdk-home", "mysql-home", "redis-server", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--classpath-file", type=Path)
    parser.add_argument("--openssl", type=Path, default=shutil.which("openssl"))
    args = parser.parse_args()
    if not __debug__ or not args.openssl or args.output.exists():
        parser.error("Requires Python assertions, local OpenSSL and a new output path")
    with tempfile.TemporaryDirectory(prefix="echo-r11-") as work:
        root = Path(work).resolve()
        certificates(root, args.openssl.resolve(strict=True))
        java = check.compile_site(args.jdk_home.resolve(), root, args.classpath_file)
        home = args.mysql_home.resolve()
        with (
            SessionRedis(args.redis_server, root, check.unused_port()) as broker,
            check.mysql(home, root) as (port, reader, site_sql),
            check.website(java, root, port, reader, site_sql, broker) as (site, password),
            private_mysql(home, root / "agent") as (db, sql),
        ):
            users = Users(site, password, broker)
            fixture = daily_probe.fixture(site_sql)
            result = asyncio.run(run(root, db, sql, broker, site_sql, fixture, users, site))
            assert sql("SELECT VERSION()") == site_sql("SELECT VERSION()")
            info = dict(x.split(":", 1) for x in broker.command("INFO", "server").splitlines() if ":" in x)
            result["environment"] = dict(
                mysql=sql("SELECT VERSION()"),
                redis=info["redis_version"],
                mode="business",
                site="Spring MVC",
                synthetic_fixture=True,
                api=2,
                workers=2,
                mtls=True,
                model=False,
                allow_publish=False,
            )
    assert not root.exists()
    assert broker.process is None
    result["cleanup"] = dict(children_stopped=True, temp_removed=True, certificates_removed=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(result, out, ensure_ascii=False, indent=2)
        out.write("\n")
    print("PASS disposable fixture removed; sanitized report written")


if __name__ == "__main__":
    main()
