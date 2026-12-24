"""Exercise Java -> Python -> Java with two real demo servers on isolated loopback ports.

Run from echoagent-python with the local venv. Requires a local JDK, MySQL 8.4
server/client binaries and a built operations-agent JAR. Never contacts the site.
"""

import argparse
import asyncio
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient

SOURCE = Path(__file__).resolve().parents[1] / "src"
HOST = "127.0.0.1"
AUTH = {"Authorization": "Bearer demo-alice"}
BASE = "/api/agent"
RUNS = BASE + "/runs"
USER = ("demo", "1001")
JAVA_COUNT = 731
PY_COUNT = 128


class Principal(BaseHTTPRequestHandler):
    """Only this authentication edge is a stub. Both Agent APIs authenticate the demo token."""

    def do_GET(self):
        if self.path != "/api/internal/agent/principal":
            self.send_error(404)
        elif self.headers.get("Authorization") != AUTH["Authorization"]:
            self.send_error(401)
        else:
            data = json.dumps({"tenantId": USER[0], "userId": USER[1]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    def log_message(self, *args):
        pass


@contextmanager
def principal():
    with ThreadingHTTPServer((HOST, 0), Principal) as stub:
        thread = threading.Thread(target=stub.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://{HOST}:{stub.server_port}/api"
        finally:
            stub.shutdown()
            thread.join()


def port():
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return sock.getsockname()[1]


@contextmanager
def serve(name, work, cmd, env, number, probe):
    base = f"http://{HOST}:{number}"
    output = work / f"{name}.log"
    isolated = {"PATH": os.defpath, "HOME": str(work), "TMPDIR": str(work), "LANG": "en_US.UTF-8", **env}
    with output.open("wb") as log:
        child = subprocess.Popen(
            cmd, cwd=work, env=isolated, stdin=subprocess.DEVNULL, stdout=log, stderr=log
        )
        try:
            until = time.monotonic() + 100
            with httpx.Client(base_url=base, trust_env=False, timeout=3) as check:
                while time.monotonic() < until and child.poll() is None:
                    try:
                        response = check.get(probe)
                        if response.status_code == 200:
                            if name == "python":
                                assert response.json() == {"status": "ok", "mode": "demo", "model": False}
                            else:
                                assert response.json()["status"] == "UP"
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.25)
                else:
                    # Diagnostics stay short. Never print environment values, SQL, credentials or log dumps.
                    lines = output.read_text(errors="replace").splitlines()
                    causes = [
                        line.split(":", 2)[1].strip() for line in lines if line.startswith("Caused by:")
                    ]
                    raise RuntimeError(f"{name} startup failed ({child.poll()}), causes {causes[-3:]}")
            yield base
        finally:
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def java_server(args, work, load):
    password = secrets.token_hex(24)
    setup = work / "schema.sql"
    setup.write_text(f"""
        CREATE DATABASE echo_rollout CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
        CREATE USER 'rollout'@'127.0.0.1' IDENTIFIED BY '{password}';
        GRANT ALL ON echo_rollout.* TO 'rollout'@'127.0.0.1';
    """)
    setup.chmod(0o600)
    load(setup)
    setup.unlink()
    sql_port = int((work / "port").read_text())
    number = port()
    cmd = [
        args.java_home / "bin/java",
        f"-Djava.io.tmpdir={work}",
        f"-Duser.home={work}",
        "-Dfile.encoding=UTF-8",
        "-jar",
        args.jar,
        "--spring.profiles.active=demo,persistent",
        f"--server.address={HOST}",
        f"--server.port={number}",
    ]
    env = {
        "AGENT_JDBC_URL": f"jdbc:mysql://{HOST}:{sql_port}/echo_rollout?serverTimezone=UTC&sslMode=REQUIRED",
        "AGENT_DB_USER": "rollout",
        "AGENT_DB_PASSWORD": password,
        "AGENT_REDIS_ENABLED": "false",
        "AGENT_OBJECT_STORE": "file",
        "AGENT_OBJECT_DIRECTORY": str(work / "java-objects"),
        "AGENT_MEMORY_ENABLED": "false",
        "AGENT_MEMORY_EMBEDDING_ENABLED": "false",
        "AGENT_FEEDBACK_EMBEDDING_ENABLED": "false",
        "AGENT_FEEDBACK_MILVUS_ENABLED": "false",
        "FEEDBACK_RERANK_ENABLED": "false",
        "FEEDBACK_COMPRESSION_ENABLED": "false",
    }
    return serve("java", work, cmd, env, number, "/actuator/health/readiness")


def seed(work, load):
    # V2__demo_video_metrics.sql contains old fixed dates. Use a fresh completed Shanghai day.
    day = datetime.now(ZoneInfo("Asia/Shanghai")).date() - timedelta(days=1)
    query = work / "fixture.sql"
    query.write_text(f"""
        REPLACE INTO echo_rollout.demo_video_metric
        (tenant_id, video_id, metric_date, metric_name, metric_value, metric_version,
         source, data_as_of, timezone_name, is_complete, is_demo)
        VALUES ('demo',1001,'{day}','bullet_count',{JAVA_COUNT},'mysql-demo-v1',
                'mysql-demo-fixture',UTC_TIMESTAMP(6),'Asia/Shanghai',TRUE,TRUE);
    """)
    load(query)
    return str(day)


def python_server(work):
    number = port()
    cmd = [
        sys.executable,
        "-B",
        "-m",
        "uvicorn",
        "echoagent.app:app",
        "--app-dir",
        str(SOURCE),
        "--workers",
        "1",
        "--host",
        HOST,
        "--port",
        str(number),
        "--no-access-log",
    ]
    env = {
        "ECHO_MODE": "demo",
        "ECHO_DATABASE": f"sqlite+aiosqlite:///{work}/python.db",
        "ECHO_ARTIFACT_DIR": str(work / "python-objects"),
        "ECHO_ALLOW_PUBLISH": "0",
    }
    return serve("python", work, cmd, env, number, "/health")


def checked(resp, status=200):
    if resp.status_code != status:
        try:
            code = resp.json().get("code")
        except (ValueError, AttributeError):
            code = None
        raise AssertionError(
            f"{resp.request.method} {resp.request.url.path} expected {status}, got {resp.status_code} ({code})"
        )
    return resp


def events(gateway, path, after=0):
    result = checked(
        gateway.get(path + "/events", headers={"Last-Event-ID": str(after), "Accept": "text/event-stream"})
    )
    assert result.headers["content-type"].startswith("text/event-stream")
    assert result.headers["x-accel-buffering"] == "no"
    rows = [json.loads(s[5:]) for s in result.iter_lines() if s.startswith("data:")]
    assert rows and [e["sequence"] for e in rows] == list(range(after + 1, after + len(rows) + 1))
    assert [e["type"] for e in rows].count("DONE") == 1 and rows[-1]["type"] == "DONE"
    assert rows[-1]["data"]["status"] == "SUCCEEDED", rows[-1]["data"]["status"]
    return rows


@dataclass
class Run:
    key: str
    body: dict
    resources: list[str]
    history: dict
    stream: list

    @property
    def path(self):
        return BASE + "/" + self.resources[0]

    def verify(self, client):
        for path, expected in self.history.items():
            assert checked(client.get(path)).json() == expected, path
        assert events(client, self.path) == self.stream
        assert events(client, self.path, len(self.stream) - 1) == self.stream[-1:]

    def readonly(self, client):
        other = client.post(RUNS, json=self.body, headers={"Idempotency-Key": self.key})
        assert checked(other, 409).json()["code"] == "REQUEST_BOUND_TO_PREVIOUS_WRITER"
        sid = self.resources[1].split("/")[1]
        for attempt in (
            client.post(RUNS, json={**self.body, "sessionId": sid}),
            client.post(self.path + "/cancel"),
            client.delete(f"{BASE}/sessions/{sid}"),
        ):
            assert checked(attempt, 409).json()["code"] == "HISTORY_READ_ONLY"
        self.verify(client)


def submit(c, config, writer, key, day, *, report=False):
    body = {"message": "给视频1001做一份观众反馈报告" if report else f"查询视频1001在{day}的弹幕数"}
    headers = {"Idempotency-Key": key}
    admission = checked(c.post(RUNS, json=body, headers=headers), 202)
    snap = admission.json()
    refs = [
        f"{kind}/{snap[name]}"
        for kind, name in (("runs", "runId"), ("sessions", "sessionId"), ("traces", "traceId"))
    ]
    path = BASE + "/" + refs[0]
    assert admission.headers["location"] == path
    stream = events(c, path)
    snapshot = checked(c.get(path)).json()
    assert snapshot["status"] == "SUCCEEDED" and snapshot["sessionId"] == snap["sessionId"]
    assert checked(c.post(RUNS, json=body, headers=headers), 202).headers["location"] == path
    session_path = BASE + "/" + refs[1] + "/messages"
    messages = checked(c.get(session_path)).json()
    assert len(messages) == 2
    eid = snapshot["answer"]["evidenceIds"][0]
    evidence_path = path + "/evidence/" + eid
    receipt = checked(c.get(evidence_path)).json()
    history = {path: snapshot, session_path: messages, evidence_path: receipt}
    if report:
        aid = checked(c.get(path + "/artifacts")).json()[0]["id"]
        report_path = f"{path}/reports/{aid}/json"
        data = checked(c.get(report_path)).json()
        assert data["originalSearchPool"]
        history[report_path] = data
    else:
        data = receipt["data"]
        expected = ("mysql-demo-fixture", JAVA_COUNT) if writer == "java" else ("synthetic-fixture", PY_COUNT)
        assert (data["source"], int(data["value"])) == expected
        assert data["date"] == day and data["demo"] is True and data["complete"] is True
    # Prove the gateway sent this run only to its intended writer, independently of its own routing table.
    with httpx.Client(headers=AUTH, trust_env=False, timeout=10) as direct:
        assert checked(direct.get(getattr(config, writer) + path)).json() == snapshot
        opposite = config.java if writer == "python" else config.python
        assert direct.get(opposite + path).status_code in {403, 404}
    return Run(key, body, refs, history, stream)


async def manage(router, config, action, manifest=None):
    routes = router.Routes(config)
    try:
        await routes.open()
        return await routes.manage(router.account(*USER), action, manifest)
    finally:
        await routes.store.close()


def transfer(router, config, source, target, epoch, runs):
    pin = asyncio.run(manage(router, config, "freeze"))
    assert pin["frozen"] and pin["writer"] == source and pin["epoch"] == epoch
    assert pin["mutations"] == 2 * len(runs)  # one new submission and one idempotent replay per run
    with TestClient(router.build_router(config), headers=AUTH) as c:
        blocked = checked(c.post(RUNS, json=runs[0].body), 409)
        assert blocked.json()["code"] == "ACCOUNT_FROZEN"
        for run in runs:
            run.verify(c)
    manifest = {
        "account": router.account(*USER),
        "source": source,
        "target": target,
        "epoch": epoch,
        "mutations": pin["mutations"],
        "active": 0,
        "uncertain": 0,
        "verified": True,
        "history": [ref for run in runs for ref in run.resources],
        "idempotencyKeys": [r.key for r in runs],
    }
    new = asyncio.run(manage(router, config, "transfer", manifest))
    assert new["writer"] == target and new["epoch"] == epoch + 1 and new["frozen"]
    assert not asyncio.run(manage(router, config, "thaw"))["frozen"]


def verify(router, config, day):
    with TestClient(router.build_router(config), headers=AUTH) as c:
        checked(c.get(BASE + "/models", headers={"Authorization": "Bearer unknown"}), 401)
        java = submit(c, config, "java", "check.java", day)
    transfer(router, config, "java", "python", 1, [java])
    with TestClient(router.build_router(config), headers=AUTH) as c:
        java.readonly(c)
        py = submit(c, config, "python", "check.python", day)
        report = submit(c, config, "python", "check.report", day, report=True)
    transfer(router, config, "python", "java", 2, [py, report])
    with TestClient(router.build_router(config), headers=AUTH) as c:
        py.readonly(c)
        report.readonly(c)
        java.verify(c)
        assert (
            checked(c.post(RUNS, json=java.body, headers={"Idempotency-Key": java.key}), 202).headers[
                "location"
            ]
            == java.path
        )
        returned = submit(c, config, "java", "check.rollback", day)
        assert returned.path != java.path
    state = asyncio.run(manage(router, config, "show"))
    assert state["writer"] == "java" and state["epoch"] == 3 and not state["frozen"]


def interrupted(*_):
    raise KeyboardInterrupt


def main():
    if not __debug__:
        raise RuntimeError("Run without -O so all verification checks are active")
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("java-home", "mysql-home", "jar"):
        parser.add_argument("--" + name, type=lambda p: Path(p).resolve(), required=True)
    args = parser.parse_args()
    for file in (
        args.jar,
        args.java_home / "bin/java",
        args.mysql_home / "bin/mysql",
        args.mysql_home / "bin/mysqld",
    ):
        if not file.is_file():
            parser.error(f"Missing local file {file}")
    signal.signal(signal.SIGTERM, interrupted)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(SOURCE))
    for key in list(os.environ):
        if key.startswith(("ECHO_", "MYSQL")):
            del os.environ[key]
    from bridgecheck.check import instance

    from echoagent import rollout

    with tempfile.TemporaryDirectory(dir="/tmp", prefix="rollout-") as tmp:
        work = Path(tmp)
        with (
            instance(args, work) as load,
            principal() as site,
            java_server(args, work, load) as java,
            python_server(work) as python,
        ):
            config = rollout.Config(f"sqlite+aiosqlite:///{work}/routing.db", site, java, python)
            verify(rollout, config, seed(work, load))
    print(
        "PASS Java -> Python -> Java. Four runs, independent writers, evidence, report, sessions, SSE replay, freeze and stale-key rejection."
    )


if __name__ == "__main__":
    main()
