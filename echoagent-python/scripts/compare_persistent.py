"""Compare synthetic dialogues with memory enabled, using only newly created local stores."""

import argparse
import os
import secrets
import signal
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
from bridgecheck.check import instance
from check_rollout import HOST, interrupted, port, serve
from compare_demo import AUTH, BASE, BOB, SHANGHAI, compare_dialogues, terminal
from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.config import Settings

MEMORIES = (("PREFERENCE", "先举例"), ("PREFERENCE", "使用中文"), ("GOAL", "学好后端"))


def memory(c):
    """Check both the visible answer and its provenance. Only called on fresh demo stores."""
    url = BASE + "/memories"
    assert c.get(url).raise_for_status().json()["items"] == []
    saved = {}
    for kind, text in MEMORIES:
        content = {"scope": {"type": "USER", "key": "self"}, "kind": kind, "text": text}
        change = {"content": content, "expectedVersion": 0}
        headers = {"Idempotency-Key": str(uuid4())}
        receipt = c.post(url, json=change, headers=headers).raise_for_status().json()
        assert c.post(url, json=change, headers=headers).raise_for_status().json() == receipt
        saved[receipt["id"]] = (kind, text)
    assert len(saved) == len(c.get(url).raise_for_status().json()["items"]) == len(MEMORIES)
    assert c.get(url, headers=BOB).raise_for_status().json()["items"] == []
    for question, group in (
        ("关于我你知道什么", None),
        ("我的偏好有哪些", "PREFERENCE"),
        ("我的目标是什么", "GOAL"),
    ):
        response = c.post(BASE + "/runs", json={"message": question}).raise_for_status()
        snap, _ = terminal(c, response)
        assert snap["status"] == "SUCCEEDED", (group, snap["status"], snap.get("errorCode"))
        expected = {key for key, (kind, _) in saved.items() if not group or group == kind}
        used = c.get(response.headers["location"] + "/memory").raise_for_status().json()["items"]
        assert {i["id"] for i in used} == expected and len(used) == len(expected), (group, len(used))
        for item in used:
            assert item["available"] and item["content"]["text"] == saved[item["id"]][1]
        for key, (_, text) in saved.items():
            assert (text in snap["answer"]["text"]) == (key in expected)
        print("PASS memory", group or "ALL", len(used), "confirmed references")


def persistent_java(args, work, load):
    # A separate account and schema. The existing rollout fixture disables memory.
    password = secrets.token_hex(24)
    setup = work / "schema.sql"
    setup.write_text(f"""
        CREATE DATABASE dialogue_test CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
        CREATE USER 'dialogue'@'127.0.0.1' IDENTIFIED BY '{password}';
        GRANT ALL ON dialogue_test.* TO 'dialogue'@'127.0.0.1';
    """)
    setup.chmod(0o600)
    load(setup)
    setup.unlink()
    sql = int((work / "port").read_text())
    http = port()
    cmd = [
        args.java_home / "bin/java",
        f"-Djava.io.tmpdir={work}",
        f"-Duser.home={work}",
        "-Dfile.encoding=UTF-8",
        "-XX:TieredStopAtLevel=1",
        "-XX:ActiveProcessorCount=2",
        "-jar",
        args.jar,
        "--spring.profiles.active=demo,persistent",
        f"--server.address={HOST}",
        f"--server.port={http}",
    ]
    env = {
        "AGENT_JDBC_URL": f"jdbc:mysql://{HOST}:{sql}/dialogue_test?serverTimezone=UTC&sslMode=REQUIRED",
        "AGENT_DB_USER": "dialogue",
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
    }
    return serve("java", work, cmd, env, http, "/actuator/health/readiness")


def seed(work, load):
    today = datetime.now(SHANGHAI).date()
    fixture = work / "metrics.sql"
    fixture.write_text(
        "".join(
            f"""
        REPLACE INTO dialogue_test.demo_video_metric
        (tenant_id, video_id, metric_date, metric_name, metric_value, metric_version,
         source, data_as_of, timezone_name, is_complete, is_demo)
        VALUES ('demo',1001,'{today - timedelta(days=i)}','bullet_count',128,'mysql-demo-v1',
                'mysql-demo-fixture',UTC_TIMESTAMP(6),'Asia/Shanghai',TRUE,TRUE);
    """
            for i in (1, 2)
        )
    )
    load(fixture)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for flag in ("java-home", "mysql-home", "jar"):
        cli.add_argument("--" + flag, type=lambda name: Path(name).resolve(), required=True)
    args = cli.parse_args()
    if not __debug__:
        cli.error("Run without -O so all validation checks are active")
    for file in (
        args.jar,
        args.java_home / "bin/java",
        args.mysql_home / "bin/mysql",
        args.mysql_home / "bin/mysqld",
    ):
        if not file.is_file():
            cli.error(f"Missing local file {file}")
    for key in list(os.environ):
        if key.startswith(("ECHO_", "MYSQL")):
            del os.environ[key]
    signal.signal(signal.SIGTERM, interrupted)
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="dialogue-") as tmp:
        work = Path(tmp)
        settings = Settings(database=f"sqlite+aiosqlite:///{work}/agent.db")
        with (
            instance(args, work) as load,
            persistent_java(args, work, load) as url,
            httpx.Client(base_url=url, headers=AUTH, trust_env=False, timeout=90) as java,
            TestClient(build_app(settings), headers=AUTH) as py,
        ):
            seed(work, load)
            compare_dialogues(java, py)
            for name, client in (("Java", java), ("Python", py)):
                print(name, "manual synthetic entries")
                memory(client)


if __name__ == "__main__":
    main()
