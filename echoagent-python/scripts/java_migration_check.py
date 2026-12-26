"""Verify an isolated Java Flyway database, migrate it and replay the original owner APIs.

Only disposable, newly initialized catalogs are accepted. Java writes with its
fixture account, but the importer gets a different account with SELECT only.
"""

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from compare_demo import AUTH, BASE, BOB, SHANGHAI, facts, terminal
from fastapi.testclient import TestClient
from multiprocess_scale import ROOT, environment, private_mysql
from sessioncheck import check

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError

JAR = ROOT.parent / "EchoVideo/agent/target/operations-agent-0.7.0-SNAPSHOT.jar"


@contextmanager
def source(home, work):
    password = secrets.token_hex(24)
    work.mkdir(mode=0o700)
    with ExitStack() as stack:
        with patch.object(check, "secrets") as generated:
            generated.token_hex.side_effect = (password, secrets.token_hex(24), secrets.token_hex(24))
            port, reader, sql = stack.enter_context(check.mysql(home, work.resolve()))
        assert not sql("SHOW TABLES")
        # Prime MySQL 8 caching_sha2_password for the SELECT-only reader via
        # the TLS client, just as the fixture's first SQL check does for Java.
        account = subprocess.check_output(
            [
                home / "bin/mysql",
                "--no-defaults",
                "--protocol=TCP",
                "--host=127.0.0.1",
                f"--port={port}",
                "--user=reader",
                "--ssl-mode=REQUIRED",
                "--skip-column-names",
                "--batch",
                "--execute=SELECT CURRENT_USER()",
                "bridgecheck",
            ],
            cwd=work,
            env={**environment(), "MYSQL_PWD": reader, "MYSQL_TEST_LOGIN_FILE": str(work / "unused")},
            creationflags=check.FLAGS,
            timeout=15,
        )
        assert account.strip() == b"reader@127.0.0.1"
        yield password, port, sql, f"mysql+asyncmy://reader:{reader}@127.0.0.1:{port}/bridgecheck"


@contextmanager
def java(args, work, password, mysql_port):
    port = check.unused_port()
    work.mkdir(mode=0o700)
    env = {
        **environment(),
        "AGENT_JDBC_URL": f"jdbc:mysql://127.0.0.1:{mysql_port}/bridgecheck?serverTimezone=UTC&sslMode=REQUIRED",
        "AGENT_DB_USER": "fixture",
        "AGENT_DB_PASSWORD": password,
        "AGENT_REDIS_ENABLED": "false",
        "AGENT_OBJECT_STORE": "file",
        "AGENT_OBJECT_DIRECTORY": str(work / "objects"),
        "AGENT_MEMORY_ENABLED": "true",
        "AGENT_MEMORY_EMBEDDING_ENABLED": "false",
        "AGENT_FEEDBACK_EMBEDDING_ENABLED": "false",
        "AGENT_FEEDBACK_MILVUS_ENABLED": "false",
        "FEEDBACK_RERANK_ENABLED": "false",
        "FEEDBACK_COMPRESSION_ENABLED": "false",
        "HARNESS_TRACE_DETAILS_ENABLED": "false",
    }
    cmd = [
        args.jdk_home / "bin/java",
        f"-Djava.io.tmpdir={work}",
        f"-Duser.home={work}",
        "-Dfile.encoding=UTF-8",
        "-XX:TieredStopAtLevel=1",
        "-XX:ActiveProcessorCount=2",
        "-jar",
        args.jar,
        "--spring.profiles.active=demo,persistent",
        "--server.address=127.0.0.1",
        f"--server.port={port}",
    ]
    log = work / "java.log"
    with log.open("wb") as out:
        process = subprocess.Popen(
            cmd,
            cwd=work,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            creationflags=check.FLAGS,
        )
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", headers=AUTH, trust_env=False, timeout=90
            ) as c:

                def ready():
                    try:
                        response = c.get("/actuator/health/readiness", timeout=2)
                        return response.status_code == 200 and response.json()["status"] == "UP"
                    except httpx.TransportError:
                        return False

                check.wait_for(process, ready, "demo,persistent")
                yield c
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def key():
    return {"Idempotency-Key": str(uuid4())}


def populate(c, sql):
    today = datetime.now(SHANGHAI).date()
    for i in (1, 2):
        sql(f"""REPLACE INTO demo_video_metric
        (tenant_id, video_id, metric_date, metric_name, metric_value, metric_version,
         source, data_as_of, timezone_name, is_complete, is_demo)
        VALUES ('demo',1001,'{today - timedelta(days=i)}','bullet_count',{514 - i},'mysql-demo-v1',
                'mysql-demo-fixture',UTC_TIMESTAMP(6),'Asia/Shanghai',TRUE,TRUE)""")
    url = BASE + "/memories"
    settings = (
        c.put(BASE + "/memory-settings/automatic", json={"expectedVersion": 0, "enabled": False})
        .raise_for_status()
        .json()
    )
    assert not settings["autoExtract"]
    topic = c.post(BASE + "/memory-topics", json={"name": "算法课程"}).raise_for_status().json()["id"]
    for i, txt in enumerate(("我喜欢用汉语回答", "我喜欢先总结", "学习算法")):
        payload = {
            "content": {
                "scope": {"type": "USER", "key": "self"},
                "kind": "PREFERENCE" if i != 2 else "GOAL",
                "text": txt,
            },
            "expectedVersion": 0,
        }
        receipt = c.post(url, json=payload, headers=key()).raise_for_status().json()
        if i == 0:
            payload.update(expectedVersion=receipt["version"])
            payload["content"]["text"] = "我喜欢用中文回答"
            c.patch(url + "/" + receipt["id"], json=payload, headers=key()).raise_for_status()
        if i == 1:
            deleted = receipt["id"]
            c.delete(
                url + "/" + receipt["id"], params={"expectedVersion": receipt["version"]}, headers=key()
            ).raise_for_status()
    payload["expectedVersion"] = 0
    payload["content"]["scope"] = {"type": "TOPIC", "key": topic}
    c.post(url, json=payload, headers=key()).raise_for_status()
    sessions = {}
    runs = {}
    artifacts = {}
    evidence = {}
    report_json = None
    sid = None
    for i, message in enumerate(
        (
            "查询视频1001昨天的弹幕数",
            "查询视频1001昨天的弹幕数",
            "给视频1001生成昨天的评论和弹幕反馈报告，不看画面",
        )
    ):
        body = {"message": message}
        if i == 1:
            body["sessionId"] = sid
        response = c.post(BASE + "/runs", json=body, headers=key()).raise_for_status()
        snap, events = terminal(c, response)
        sid = snap["sessionId"]
        assert snap["status"] == "SUCCEEDED"
        path = response.headers["location"]
        sessions[BASE + "/sessions/" + sid + "/messages"] = (
            c.get(BASE + "/sessions/" + sid + "/messages").raise_for_status().json()
        )
        runs[path] = (snap, events)
        current = facts(c, snap)
        assert current
        if i < 2:
            assert current[0]["data"]["value"] == 513
        for entry in current:
            evidence[path + "/evidence/" + entry["id"]] = entry
        for row in c.get(path + "/artifacts").raise_for_status().json():
            html = row["mediaType"] == "text/html"
            part = path + ("/reports/" if html else "/artifacts/") + row["artifactId"]
            response = c.get(part).raise_for_status()
            assert hashlib.sha256(response.content).hexdigest() == row["sha256"]
            artifacts[part] = row
            if html:
                report_json = part + "/json"
    assert len(sessions) == 2 and len(runs) == 3 and report_json
    json_response = c.get(report_json).status_code
    assert json_response == 404
    prefs = c.get(BASE + "/memory-settings").raise_for_status().json()
    assert prefs["eraseEpoch"] == 1 and prefs["consentEpoch"] == 1 and not prefs["autoExtract"]
    retained = c.get(url).raise_for_status().json()["items"]
    assert sorted(item["version"] for item in retained) == [1, 2]
    scoped = url + "?scopeType=TOPIC&scopeKey=" + topic
    topic_items = c.get(scoped).raise_for_status().json()["items"]
    assert len(topic_items) == 1
    return dict(
        sessions=sessions,
        runs=runs,
        evidence=evidence,
        artifacts=artifacts,
        report=(report_json, json_response),
        settings=prefs,
        topics=c.get(BASE + "/memory-topics").raise_for_status().json(),
        memory={url: retained, scoped: topic_items},
        deleted=deleted,
    )


def readback(target, fixture):
    count = 0

    def denied(client, path):
        nonlocal count
        assert client.get(path, headers=BOB).status_code in (403, 404)
        count += 1

    with (
        patch.dict(os.environ, {**environment(), "ECHO_MEMORY_ENABLED": "1"}, clear=True),
        TestClient(build_app(Settings(storage_normalized=True, database=target)), headers=AUTH) as client,
    ):

        def fetch(path):
            return client.get(path).raise_for_status().json()

        assert fetch(BASE + "/memory-settings") == fixture["settings"]
        assert fetch(BASE + "/memory-topics") == fixture["topics"]
        assert client.get(BASE + "/memory-topics", headers=BOB).json() == []
        for path, expected in fixture["memory"].items():

            def keep(rows):
                return [{k: row[k] for k in ("id", "content", "version", "sequence")} for row in rows]

            assert keep(fetch(path)["items"]) == keep(expected)
            assert all(row["id"] != fixture["deleted"] for row in expected)
            assert not client.get(path, headers=BOB).raise_for_status().json()["items"]
        for path, expected in fixture["sessions"].items():
            actual = fetch(path)
            assert len(actual) == len(expected)
            for a, b in zip(actual, expected, strict=True):
                # Java renders the stored USER / ASSISTANT roles in lowercase.
                assert a["role"] == b["role"].upper()
                assert all(a[k] == b[k] for k in ("id", "sequence", "runId", "text"))
            denied(client, path)
        for path, (expected, types) in fixture["runs"].items():
            actual = fetch(path)
            assert all(actual[k] == expected[k] for k in ("sessionId", "runId", "turnSeq", "status"))
            assert actual["answer"]["text"] == expected["answer"]["text"]
            stream = client.get(path + "/events").raise_for_status()
            events = [json.loads(s[5:]) for s in stream.iter_lines() if s.startswith("data:")]
            assert [e["type"] for e in events] == types
            assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
            denied(client, path)
            denied(client, path + "/events")
        for path, expected in fixture["evidence"].items():
            actual = fetch(path)
            assert (actual["id"], actual["runId"]) == (expected["id"], expected["runId"])
            if expected["data"]:
                assert actual["data"] == expected["data"]
            denied(client, path)
        for path, expected in fixture["artifacts"].items():
            data = client.get(path).raise_for_status()
            assert len(data.content) == expected["sizeBytes"]
            assert hashlib.sha256(data.content).hexdigest() == expected["sha256"]
            denied(client, path)
        path, expected = fixture["report"]
        assert client.get(path).status_code == expected
        denied(client, path)
    return dict(
        cross_account_denials=count,
        role_case_normalized=True,
        account_scoped_memories=True,
        session_texts=True,
        run_snapshots=True,
        sse_order=True,
        artifact_sha256=True,
        report_html=True,
        json_http=expected,
    )


def cli(action, dsn, target, objects):
    run = subprocess.run(
        [sys.executable, "-m", "echoagent.java_migration", action],
        cwd=ROOT,
        env={
            **environment(),
            "ECHO_STORAGE_NORMALIZED": "1",
            "ECHO_MIGRATION_SOURCE": dsn,
            "ECHO_MIGRATION_TARGET": target,
            "ECHO_JAVA_OBJECT_DIR": str(objects),
        },
        capture_output=True,
        timeout=180,
        stdin=subprocess.DEVNULL,
        creationflags=check.FLAGS,
    )
    if run.returncode:
        error = run.stderr.decode(errors="replace").strip()
        if not (error.startswith("JAVA_MIGRATION_") and error.isidentifier() and len(error) < 80):
            error = "MIGRATION_PROCESS_FAILED"
        raise RuntimeError(f"{action} {error}")
    return json.loads(run.stdout)


def blocked(dsn, sql, rid):
    """Simulate one un-drained marker on the disposable fixture only. Restore the exact row."""
    from echoagent.java_migration import run

    where = f"WHERE run_id='{UUID(rid)}'"
    assert sql("SELECT status,history_visible FROM agent_run " + where) == "SUCCEEDED\t1"
    sql("UPDATE agent_run SET status='RUNNING',history_visible=0 " + where)
    try:
        try:
            asyncio.run(run("inspect", dsn))
        except AgentError as exc:
            assert (exc.code, exc.status) == ("JAVA_MIGRATION_NOT_DRAINED", 409)
            return exc.code
        raise AssertionError("In-flight source accepted")
    finally:
        sql("UPDATE agent_run SET status='SUCCEEDED',history_visible=1 " + where)


def check_migration(args):
    with tempfile.TemporaryDirectory(prefix="java-migration-") as tmp:
        root = Path(tmp).resolve()
        with source(args.mysql_home, root / "source") as (password, port, sql, dsn):
            with java(args, root / "java", password, port) as c:
                fixture = populate(c, sql)
                for _ in range(100):
                    if sql("SELECT COUNT(*) FROM agent_outbox WHERE status='PENDING'") == "0":
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError("Java outbox did not drain")
            print("PASS Java Flyway, terminal runs and owner history", flush=True)
            assert sql("SELECT COUNT(*) FROM flyway_schema_history WHERE success=1 AND type='SQL'") == "36"
            assert sql("SELECT @@collation_database") == "utf8mb4_bin"
            run = next(iter(fixture["runs"].values()))[0]
            refused = blocked(dsn, sql, run["runId"])
            objects = root / "java/objects"
            assert any(objects.glob("ar_*.json")) and any(objects.glob("rp_*.html"))
            original = manifest(objects)
            with private_mysql(args.mysql_home, root / "target") as (target, target_sql):
                stats = cli("inspect", dsn, target, objects)
                assert stats["flyway"] == "36" and len(stats["tables"]) == 58
                result = cli("migrate", dsn, target, objects)
                assert result == cli("verify", dsn, target, objects) == cli("migrate", dsn, target, objects)
                counts = result["counts"]
                for name, value in dict(
                    accounts=1,
                    sessions=2,
                    runs=3,
                    messages=6,
                    done=3,
                    artifacts=len(fixture["artifacts"]),
                    events=sum(len(t) for _, t in fixture["runs"].values()),
                    evidence=5,
                    feedback_jobs=1,
                    reports=1,
                    memories=3,
                    topics=1,
                    tombstones=1,
                ).items():
                    assert counts[name] == value, name
                print("PASS inspect, migrate, verify and idempotent recheck", flush=True)
                summary = readback(target, fixture)
                assert original == manifest(objects)
                assert sql("SELECT VERSION()") == target_sql("SELECT VERSION()")
                report = dict(
                    mysql=sql("SELECT VERSION()"),
                    profiles=["demo", "persistent"],
                    model="java-scripted-demo",
                    external_model=False,
                    flyway=stats["flyway"],
                    source_tables=len(stats["tables"]),
                    source_select_only=True,
                    counts=counts,
                    not_drained=refused,
                    object_bytes_unchanged=True,
                    verify=True,
                    migrate_again=True,
                    python=summary,
                )
    assert not root.exists()
    return dict(**report, cleanup=True)


def manifest(objects):
    return {p.name: hashlib.sha256(p.read_bytes()).digest() for p in objects.iterdir() if p.is_file()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jdk-home", required=True, type=Path)
    parser.add_argument("--mysql-home", required=True, type=Path)
    parser.add_argument("--jar", type=Path, default=JAR)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or not __debug__:
        parser.error("Use a fresh output path and enable assertions")
    for attr in ("jar", "jdk_home", "mysql_home"):
        setattr(args, attr, getattr(args, attr).resolve(strict=True))
    report = check_migration(args)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2)
        out.write("\n")
    print("PASS real Java migration and Python HTTP readback")


if __name__ == "__main__":
    main()
