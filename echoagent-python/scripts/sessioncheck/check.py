"""Run the real website login and read-side controllers against a fresh MySQL instance with optional isolated Redis."""

import argparse
import base64
import json
import multiprocessing
import os
import secrets
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from xml.etree import ElementTree

import httpx
from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.config import Settings

if __package__:
    from .redis_probe import SessionRedis
else:
    from redis_probe import SessionRedis

HERE = Path(__file__).resolve().parent
SITE = HERE.parents[2] / "EchoVideo"
DATA = HERE.parent / "bridgecheck"
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def unused_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_for(process, ready, name):
    for _ in range(600):
        if process.poll() is not None:
            raise RuntimeError(f"{name} exited with {process.returncode}")
        if ready():
            return
        time.sleep(0.1)
    raise TimeoutError(name)


@contextmanager
def mysql(home, work, processor=None):
    """No existing server, defaults file, client login path or database is used."""
    data = work / "db"
    data.mkdir()
    port = unused_port()
    root, reader = secrets.token_hex(24), secrets.token_hex(24)
    env = {k: v for k, v in os.environ.items() if not k.startswith("MYSQL")}
    env["MYSQL_TEST_LOGIN_FILE"] = str(work / "unused")
    server = [
        home / "bin/mysqld",
        "--no-defaults",
        f"--basedir={home}",
        f"--datadir={data}",
        f"--tmpdir={work}",
        f"--pid-file={work / 'mysql.pid'}",
        "--skip-name-resolve",
        "--mysqlx=OFF",
        "--skip-log-bin",
        "--secure-file-priv=NULL",
        "--default-time-zone=+00:00",
        "--innodb-buffer-pool-size=64M",
        "--console",
    ]
    if os.name == "posix":
        server.append(f"--socket={work / 'mysql.sock'}")
    client = [
        "--no-defaults",
        "--protocol=TCP",
        "--host=127.0.0.1",
        f"--port={port}",
        "--user=fixture",
        "--connect-timeout=3",
    ]
    bootstrap = work / "bootstrap.sql"
    bootstrap.write_text(
        f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{secrets.token_hex(24)}';\n"
        "CREATE DATABASE bridgecheck CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;\n"
        f"CREATE USER 'fixture'@'127.0.0.1' IDENTIFIED BY '{root}';\n"
        "GRANT ALL ON bridgecheck.* TO 'fixture'@'127.0.0.1';\n"
        "GRANT SHUTDOWN ON *.* TO 'fixture'@'127.0.0.1';\n"
        f"CREATE USER 'reader'@'127.0.0.1' IDENTIFIED BY '{reader}';\n"
        "GRANT SELECT ON bridgecheck.* TO 'reader'@'127.0.0.1';\n"
        + (
            f"CREATE USER 'processor'@'127.0.0.1' IDENTIFIED BY '{processor}';\n"
            "GRANT SELECT,INSERT,UPDATE ON bridgecheck.* TO 'processor'@'127.0.0.1';\n"
            if processor
            else ""
        ),
        encoding="ascii",
    )
    bootstrap.chmod(0o600)
    server_env = dict(cwd=work, env=env, creationflags=FLAGS)
    client_env = dict(cwd=work, env={**env, "MYSQL_PWD": root}, creationflags=FLAGS)

    def sql(statement):
        return (
            subprocess.check_output(
                [
                    home / "bin/mysql",
                    *client,
                    "--default-character-set=utf8mb4",
                    "--batch",
                    "--raw",
                    "--skip-column-names",
                    "bridgecheck",
                ],
                input=statement.encode(),
                **client_env,
            )
            .decode()
            .strip()
        )

    log = work / "mysql.log"
    with log.open("wb") as output:
        subprocess.run(
            [*server, "--initialize-insecure", "--skip-networking"],
            **server_env,
            stdout=output,
            stderr=subprocess.STDOUT,
            check=True,
        )
        process = subprocess.Popen(
            [*server, "--bind-address=127.0.0.1", f"--port={port}", f"--init-file={bootstrap}"],
            **server_env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for(process, lambda: b"ready for connections" in log.read_bytes(), "MySQL")
            bootstrap.unlink()
            directory, host, version = sql("SELECT @@datadir, @@bind_address, @@version;").split("\t")
            if Path(directory).resolve() != data or host != "127.0.0.1":
                raise RuntimeError("Unexpected database instance")
            print(f"MySQL {version} on loopback, private schema")
            yield port, reader, sql
        finally:
            if process.poll() is None:
                try:
                    subprocess.run(
                        [home / "bin/mysqladmin", *client, "shutdown"], **client_env, timeout=20, check=True
                    )
                finally:
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()


def compile_site(jdk, work, classpath_file=None):
    # Reuse the exact website test classpath. A JDK argument file avoids the Windows command-line limit.
    report = SITE / "target/surefire-reports/TEST-com.orangecode.tianmu.utils.JwtUtilTest.xml"
    if classpath_file:
        cp = classpath_file.read_text(encoding="utf-8").strip()
        if not cp or any(char in cp for char in ('"', "\n", "\r")):
            raise ValueError("Expected one test classpath line")
    else:
        cp = ElementTree.parse(report).find(".//property[@name='surefire.test.class.path']").attrib["value"]
    path = (str(work) + os.pathsep + cp).replace("\\", "/")
    (work / "classpath").write_text(f'-cp "{path}"\n', encoding="utf-8")
    subprocess.run(
        [
            jdk / "bin/javac",
            "@classpath",
            "-proc:none",
            "-parameters",
            "-encoding",
            "UTF-8",
            "-d",
            work,
            HERE / "BridgeSite.java",
        ],
        cwd=work,
        creationflags=FLAGS,
        check=True,
    )
    return [
        jdk / "bin/java",
        "@classpath",
        f"-Djava.io.tmpdir={work}",
        "-Dfile.encoding=UTF-8",
        "-Djava.awt.headless=true",
        "BridgeSite",
    ]


@contextmanager
def website(java, work, port, reader, sql, redis, media=None, *, browser=False):
    password = secrets.token_hex(16)
    subprocess.run(
        [*java, "seed"],
        cwd=work,
        check=True,
        creationflags=FLAGS,
        env={**os.environ, "SITE_TEST_PASSWORD": password},
    )
    encoded = (work / "hash").read_text(encoding="ascii")
    sql(
        (DATA / "schema.sql").read_text(encoding="utf-8")
        + "\n"
        + (DATA / "likes.sql").read_text(encoding="utf-8")
        + f"""
        ALTER TABLE user ADD state VARCHAR(16) DEFAULT 'normal', ADD is_delete INT DEFAULT 0,
            ADD email VARCHAR(80), ADD password VARCHAR(128), ADD phone VARCHAR(30), ADD avatar VARCHAR(100),
            ADD gender INT, ADD description VARCHAR(100), ADD role VARCHAR(40), ADD create_time DATETIME,
            ADD update_time DATETIME;
        UPDATE user SET email=CONCAT('user',user_id,'@example.org'),password='{encoded}' WHERE user_id IN(43,88);
        CREATE TABLE user_stats(user_id BIGINT PRIMARY KEY,followers INT,following INT,video_count INT,
            coin_count INT,create_time DATETIME,update_time DATETIME,is_delete INT DEFAULT 0);
        INSERT INTO user_stats(user_id) VALUES (43),(88);
        """
    )
    env = {
        **os.environ,
        **(redis.site_env() if redis else {}),
        **(media.env if media else {}),
        **({"SITE_BROWSER": "1"} if browser else {}),
        "SITE_PORT": str(port),
        "SITE_READER_PASSWORD": reader,
        "JWT_SECRET_BASE64": base64.b64encode(secrets.token_bytes(48)).decode(),
    }
    ready = work / "ready"
    with (work / "site.log").open("wb") as log:
        proc = subprocess.Popen(
            java,
            cwd=work,
            env=env,
            stdin=subprocess.PIPE,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=FLAGS,
        )
        try:
            wait_for(proc, ready.exists, "Spring MVC")
            yield f"http://127.0.0.1:{int(ready.read_text())}/api", password
        except Exception:
            # Never print HTTP request bodies, SQL bootstrap data or generated secrets.
            print(
                "\n".join(
                    line
                    for line in (work / "site.log").read_text(encoding="utf-8", errors="replace").splitlines()
                    if line.startswith(("Caused by:", "Exception in thread", "SEVERE:"))
                )[:1300]
            )
            raise
        finally:
            if proc.poll() is None:
                proc.stdin.close()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def login(url, uid, password):
    result = httpx.post(
        url + "/user/loginPassword",
        json={"account": f"user{uid}@example.org", "password": password},
        timeout=15,
        trust_env=False,
    )
    data = result.raise_for_status().json()["data"]
    assert str(data["userId"]) == str(uid)
    return {"Authorization": "Bearer " + data["token"]}


def finish(client, path, *, calls=0):
    stream = client.get(path + "/events").raise_for_status()
    events = [json.loads(line[5:]) for line in stream.iter_lines() if line.startswith("data:")]
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert sum(e["type"] == "DONE" for e in events) == 1 and events[-1]["type"] == "DONE"
    snapshot = client.get(path).raise_for_status().json()
    assert snapshot["totalModelCalls"] == calls, (snapshot["errorCode"], snapshot["totalModelCalls"])
    return snapshot, events


def worker(settings, headers, prompt, report):
    """Die after the business read is durable, without calling Service.close()."""
    with TestClient(build_app(settings), headers=headers) as client:
        svc = client.app.state.service
        calls = []

        async def record(request):
            calls.append(request.url.path)

        async def power_loss(identity, rid, *_):
            assert calls.count("/api/internal/agent/metrics") == 1, calls
            assert await svc.store.get(identity.owner, "graph_checkpoints", rid)
            report.send("/api/agent/runs/" + rid)
            os._exit(71)

        svc.client.event_hooks["request"].append(record)
        svc.ledger.deliver = power_loss
        response = client.post("/api/agent/runs", json={"message": prompt})
        path = response.raise_for_status().headers["location"]
        client.get(path + "/events").raise_for_status()
        raise RuntimeError("Worker failed to reach the pre-delivery boundary")


def interrupt(settings, headers, prompt):
    ctx = multiprocessing.get_context("spawn")
    receive, send = ctx.Pipe(duplex=False)
    child = ctx.Process(target=worker, args=(settings, headers, prompt, send))
    child.start()
    send.close()
    try:
        child.join(timeout=40)
        assert child.exitcode == 71, child.exitcode
        return receive.recv()
    finally:
        if child.is_alive():
            child.kill()
            child.join()
        receive.close()
        child.close()


def verify_redis(client, redis, url, password, other, saved, report):
    """Exercise only the two synthetic authors whose keys the Java login wrote."""

    def rejected(headers, endpoints, status, code):
        for endpoint in endpoints:
            response = client.get(endpoint, headers=headers)
            assert response.status_code == status, (endpoint, response.status_code)
            expected = {
                "UNAUTHORIZED": (
                    "Bearer authentication required"
                    if "/reports/" in endpoint
                    else "Bearer authentication is required"
                ),
                "BUSINESS_UNAVAILABLE": "Business service unavailable",
            }
            assert response.json() == {"code": code, "message": expected[code]}

    # A second login must supersede an active key, independently of logout.
    prior = {"Authorization": client.headers["Authorization"]}
    time.sleep(1.1)
    rotated = login(url, 43, password)
    redis.verify_session(43, rotated)
    rejected(prior, saved, 401, "UNAUTHORIZED")
    assert client.get(report, headers=rotated).raise_for_status().content == saved[report]
    redis.expire_session(43)
    rejected(rotated, saved, 401, "UNAUTHORIZED")
    redis.verify_session(88, other)
    assert client.get(report, headers=other).status_code == 404
    print(
        f"PASS Redis replaced active JWT and expired the new session, all {len(saved)} reads denied, peer intact"
    )

    # Check that Redis outage is distinct from revocation. No cached identity
    # or previously delivered report may substitute for live authorization.
    time.sleep(1.1)
    fresh = login(url, 43, password)
    redis.verify_session(43, fresh)
    assert client.get(report, headers=fresh).raise_for_status().content == saved[report]
    redis.stop()
    rejected(fresh, [report], 503, "BUSINESS_UNAVAILABLE")
    redis.start()
    # Lettuce may take a moment to reconnect. Only an unavailable response
    # or an unauthenticated response is safe while the store is empty.
    deadline = time.monotonic() + 20
    while True:
        probe = client.get(report, headers=fresh)
        if probe.status_code == 401:
            break
        assert probe.status_code == 503 and probe.json()["code"] == "BUSINESS_UNAVAILABLE"
        if time.monotonic() >= deadline:
            raise AssertionError("Java did not reconnect to the new empty Redis instance")
        time.sleep(0.2)
    rejected(fresh, saved, 401, "UNAUTHORIZED")
    time.sleep(1.1)
    restored = login(url, 43, password)
    redis.verify_session(43, restored)
    rejected(fresh, [report], 401, "UNAUTHORIZED")
    assert client.get(report, headers=restored).raise_for_status().content == saved[report]
    print("PASS Redis outage 503, empty restart 401, website re-login restored identical report JSON")


def verify(work, url, password, sql, redis):
    owner = login(url, 43, password)
    other = login(url, 88, password)
    if redis:
        ttl = redis.verify_session(43, owner)
        redis.verify_session(88, other)
        print(f"PASS Redis contains both website-issued JWTs, owner PTTL {ttl} ms")
    cfg = Settings(bridge_url=url, database="sqlite+aiosqlite:///" + (work / "agent.db").as_posix())
    day = sql("SELECT DATE(create_time+INTERVAL 8 HOUR) FROM bullet WHERE bullet_id=1;")
    metric = f"查询视频1001在{day}的弹幕数"

    def submit_report(client):
        return client.post(
            "/api/agent/runs",
            headers={"Idempotency-Key": "session-report-v8"},
            json={"message": f"给视频1001生成{day}的观众反馈报告"},
        )

    with TestClient(build_app(cfg), headers=owner) as client:
        report = submit_report(client)
        path = report.raise_for_status().headers["location"]
        snap, events = finish(client, path)
        assert snap["status"] == "SUCCEEDED", snap["errorCode"]
        [eid] = snap["answer"]["evidenceIds"]
        evidence = path + "/evidence/" + eid
        feedback = client.get(evidence).raise_for_status().json()["feedback"]
        assert not feedback["demo"]
        assert (feedback["counts"]["comments"], feedback["counts"]["danmaku"]) == (5, 4)
        [html] = [e["data"]["url"] for e in events if e["type"] == "ARTIFACT_READY"]
        messages = f"/api/agent/sessions/{snap['sessionId']}/messages"
        resources = [path, path + "/events", path + "/artifacts", evidence, html, html + "/json", messages]
        saved = {p: client.get(p).raise_for_status().content for p in resources}
        token = owner["Authorization"].split()[1].encode()
        assert all(token not in body for body in saved.values())
        assert len(json.loads(saved[html + "/json"])["originalSearchPool"]) == 9
    print("PASS website login, JWT, MySQL snapshot, 5 comments + 4 danmaku, SSE and report")
    pending = interrupt(cfg, owner, metric)
    httpx.get(url + "/user/logout", params={"userId": 43}, headers=owner, trust_env=False).raise_for_status()
    if redis:
        assert redis.command("PTTL", "43") == "-2"
        redis.verify_session(88, other)
    with TestClient(build_app(cfg), headers=owner) as client:
        assert submit_report(client).status_code == 401
        assert client.get(pending + "/events").status_code == 401
        assert client.get(pending + "/events", headers=other).status_code == 404
        assert client.get(path).status_code == 401
        # JWTs from two logins within a single second can have identical issue times.
        time.sleep(1.1)
        renewed = login(url, 43, password)
        assert renewed != owner
        if redis:
            redis.verify_session(43, renewed)
        assert client.get(path).status_code == 401
        client.headers.update(renewed)
        replay = submit_report(client).raise_for_status()
        assert replay.headers["location"] == path and replay.json() == snap
        assert client.get(pending).json()["status"] == "RUNNING"
        calls = []

        async def record(request):
            calls.append(request.url.path)

        client.app.state.service.client.event_hooks["request"].append(record)
        restored, _ = finish(client, pending)
        assert "/api/internal/agent/authorize" in calls and "/api/internal/agent/metrics" not in calls, calls
        assert restored["status"] == "SUCCEEDED", restored["errorCode"]
        [eid] = restored["answer"]["evidenceIds"]
        data = client.get(pending + "/evidence/" + eid).raise_for_status().json()["data"]
        assert data["value"] == 4 and not data["demo"] and data["date"] == day
        for p in resources:
            assert client.get(p, headers=other).status_code == 404
            assert client.get(p).raise_for_status().content == saved[p]
        sql("UPDATE user SET state='paused' WHERE user_id=43;")
        assert client.get(path).status_code == 401
        sql("UPDATE user SET state='normal' WHERE user_id=43;")
    print("PASS logout 401, other account 404, new JWT, recovered count 4 without reread and account pause")
    revoked = interrupt(cfg, renewed, metric)
    sql("UPDATE video SET is_delete=1 WHERE video_id=1001;")
    with TestClient(build_app(cfg), headers=renewed) as client:
        assert submit_report(client).status_code == 403
        for p in resources:
            assert client.get(p).status_code == 403, p
        blocked, events = finish(client, revoked)
        assert blocked["status"] == "FAILED" and blocked["errorCode"] == "FORBIDDEN"
        assert blocked["answer"] is None and not any(e["type"] in {"TEXT_DELTA", "ANSWER"} for e in events)
        sql("UPDATE video SET is_delete=0 WHERE video_id=1001;")
        assert submit_report(client).raise_for_status().json() == snap
        assert client.get(html + "/json").raise_for_status().content == saved[html + "/json"]
        if redis:
            verify_redis(client, redis, url, password, other, saved, html + "/json")
    print(
        f"PASS revocation blocked {len(resources)} reads, idempotent replay and staged delivery; restored JSON matched"
    )


def main():
    if not __debug__:
        raise RuntimeError("Run without -O to enable verification assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jdk-home", required=True, type=Path)
    parser.add_argument("--mysql-home", required=True, type=Path)
    parser.add_argument(
        "--site-classpath-file",
        type=Path,
        help="Optional website test classpath, with compiled website classes and dependencies",
    )
    parser.add_argument(
        "--redis-server",
        type=Path,
        help="Start a disposable redis-server with its adjacent redis-cli. Omit for mock sessions.",
    )
    parser.add_argument("--minio-server", type=Path, help="Disposable MinIO for the extra media checks")
    parser.add_argument("--ffmpeg", type=Path, help="FFmpeg executable for the silent synthetic clip")
    parser.add_argument(
        "--access-output", type=Path, help="Run only the A6 access matrix, writing a new JSON"
    )
    parser.add_argument(
        "--fixture-object-store",
        action="store_true",
        help="Use a loopback HTTP object double for A6 when no MinIO server is available",
    )
    parser.add_argument(
        "--daily-output",
        type=Path,
        help="Run only the isolated daily follow-up checks, writing a new sanitized JSON report",
    )
    parser.add_argument(
        "--browser-dist",
        type=Path,
        help="Local Vue build for Playwright (--daily-output or --site-output)",
    )
    parser.add_argument(
        "--site-output", type=Path, help="Run the website A1-A5 matrix and write a new sanitized JSON"
    )
    parser.add_argument("--site-model-port", type=int, help="Loopback-only provider port for A1")
    parser.add_argument("--site-model-name", help="Local provider model ID for A1")
    parser.add_argument("--site-model-followups", action="store_true", help="Continue A1 with two follow-ups")
    args = parser.parse_args()
    model = None
    if args.site_model_followups and (args.site_model_port is None or not args.site_model_name):
        parser.error("--site-model-followups requires --site-model-port and --site-model-name")
    if args.site_model_port is not None or args.site_model_name is not None:
        if not args.site_output or args.site_model_port is None or not args.site_model_name:
            parser.error("--site-model-port and --site-model-name require each other and --site-output")
        from echoagent.local_provider import demo_options

        try:
            model = demo_options(args.site_model_port, args.site_model_name, structured=True, web_port=None)
        except ValueError as error:
            parser.error(str(error))
    if sum(bool(p) for p in (args.daily_output, args.access_output, args.site_output)) > 1:
        parser.error("Select a single check and output path")
    if args.browser_dist and not (args.daily_output or args.site_output):
        parser.error("--browser-dist requires --daily-output or --site-output")
    if args.site_output:
        if not (args.browser_dist and args.redis_server and args.minio_server and args.ffmpeg):
            parser.error("--site-output requires --browser-dist, --redis-server, --minio-server and --ffmpeg")
        if args.site_output.exists() or args.site_output.is_symlink():
            parser.error("Choose a new --site-output path")
    if args.daily_output:
        if args.minio_server or args.ffmpeg:
            parser.error("Daily checks and media checks use different video fixtures")
        if args.daily_output.exists() or args.daily_output.is_symlink():
            parser.error("Choose a new --daily-output path")
    if args.fixture_object_store and not args.access_output:
        parser.error("--fixture-object-store requires --access-output")
    if args.access_output:
        if not args.ffmpeg or bool(args.minio_server) == args.fixture_object_store:
            parser.error("A6 requires --ffmpeg and one of --minio-server or --fixture-object-store")
        if args.access_output.exists() or args.access_output.is_symlink():
            parser.error("Choose a new --access-output path")
    elif (args.minio_server or args.ffmpeg) and not (args.minio_server and args.ffmpeg and args.redis_server):
        parser.error("Media checks require --ffmpeg, --minio-server and --redis-server together")
    for key in list(os.environ):
        if key.startswith(("ECHO_", "MYSQL", "SPRING_", "AGENT_", "SITE_", "REDIS")) or key.lower().endswith(
            "_proxy"
        ):
            del os.environ[key]
    os.environ["NO_PROXY"] = "127.0.0.1"
    # A deep checkout may exceed the Unix-domain socket path limit. Always
    # keep the server socket inside this probe's private directory.
    if os.name == "posix":
        parent = Path("/tmp").resolve(strict=True)
    elif args.site_classpath_file:
        parent = Path(tempfile.gettempdir()).resolve(strict=True)
    else:
        parent = (SITE / "target").resolve(strict=True)
        if parent != SITE.resolve() / "target":
            raise RuntimeError("Expected the website's own Maven output directory")
    with tempfile.TemporaryDirectory(prefix="sessions-", dir=parent) as temp:
        work = Path(temp).resolve(strict=True)
        assert work.parent == parent
        if not args.redis_server:
            print("Online sessions use the in-memory test double")
        sessions = (
            SessionRedis(args.redis_server, work, unused_port()) if args.redis_server else nullcontext()
        )
        media_store = nullcontext()
        if args.minio_server or args.fixture_object_store:
            if __package__:
                from .media_probe import media, verify_media
            else:
                from media_probe import media, verify_media

            if args.fixture_object_store:
                if __package__:
                    from .access_probe import fixture_media
                else:
                    from access_probe import fixture_media

                media_store = fixture_media(work, args.ffmpeg)
            else:
                media_store = media(
                    work, args.minio_server, args.ffmpeg, unused_port(), duration=8 if args.site_output else 4
                )
        java = compile_site(args.jdk_home.resolve(), work, args.site_classpath_file)
        with (
            sessions as redis,
            media_store as objects,
            mysql(
                args.mysql_home.resolve(), work, objects.env["SITE_PROCESSOR_PASSWORD"] if objects else None
            ) as (port, reader, sql),
            website(java, work, port, reader, sql, redis, objects, browser=bool(args.site_output)) as (
                url,
                password,
            ),
        ):
            if output_path := args.site_output or args.daily_output:
                if args.site_output:
                    if __package__:
                        from .site_probe import verify_site
                    else:
                        from site_probe import verify_site

                    report = verify_site(
                        url,
                        sql,
                        password,
                        args.browser_dist,
                        redis,
                        objects,
                        model=model,
                        followups=args.site_model_followups,
                    )
                    total = report["total"]
                elif args.browser_dist:
                    if __package__:
                        from .browser_probe import verify_browser
                    else:
                        from browser_probe import verify_browser

                    report = verify_browser(url, sql, password, args.browser_dist, bool(redis))
                    total = report["total"]
                else:
                    if __package__:
                        from .daily_probe import verify_daily
                    else:
                        from daily_probe import verify_daily

                    report = verify_daily(
                        url, sql, login(url, 43, password), login(url, 88, password), finish, bool(redis)
                    )
                    total = len(report["turns"])
                output_path.parent.mkdir(parents=True, exist_ok=True)
                with output_path.open("x", encoding="utf-8") as output:
                    json.dump(report, output, ensure_ascii=False, indent=2)
                    output.write("\n")
                print(
                    "Site checks:" if args.site_output else "Daily metric checks:",
                    report["passed"],
                    "/",
                    total,
                )
                if report["passed"] != total:
                    raise SystemExit(1)
                return
            if not args.access_output:
                verify(work, url, password, sql, redis)
            if objects:
                result = verify_media(
                    work, url, sql, objects, login(url, 43, password), login(url, 88, password), finish
                )
                if args.access_output:
                    result.update(
                        sessions="redis" if redis else "in_memory_double",
                        objectStore="minio" if args.minio_server else "loopback_http_double",
                        syntheticMedia=True,
                    )
                    args.access_output.parent.mkdir(parents=True, exist_ok=True)
                    with args.access_output.open("x", encoding="utf-8") as output:
                        json.dump(result, output, ensure_ascii=False, indent=2)
                        output.write("\n")


if __name__ == "__main__":
    main()
