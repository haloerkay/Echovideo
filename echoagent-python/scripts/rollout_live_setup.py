"""Real, loopback-only R13 fixtures. No supplied HTTP origin, account or database URL."""

import asyncio
import os
import tempfile
import threading
from collections import Counter
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from check_rollout import serve
from fastapi import FastAPI, Request, Response
from multiprocess_scale import environment, private_mysql
from multiprocess_site_check import Users, originals
from sessioncheck import check, daily_probe
from sessioncheck.media_probe import serving
from sessioncheck.redis_probe import SessionRedis
from sqlalchemy.engine import make_url

from echoagent import rollout
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import Principal


def java_agent(args, work, bridge, db):
    url = make_url(db)
    assert url.host == "127.0.0.1" and url.database == "bridgecheck"
    port = check.unused_port()
    cmd = [
        args.jdk_home / "bin/java",
        f"-Djava.io.tmpdir={work}",
        f"-Duser.home={work}",
        "-Dfile.encoding=UTF-8",
        "-XX:TieredStopAtLevel=1",
        "-XX:ActiveProcessorCount=2",
        "-jar",
        args.jar,
        "--spring.profiles.active=demo,business,persistent",
        "--server.address=127.0.0.1",
        f"--server.port={port}",
    ]
    env = {
        **environment(),
        "TEMP": str(work),
        "TMP": str(work),
        "BUSINESS_BASE_URL": bridge,
        "AGENT_JDBC_URL": f"jdbc:mysql://127.0.0.1:{url.port}/bridgecheck?serverTimezone=UTC&sslMode=REQUIRED",
        "AGENT_DB_USER": url.username,
        "AGENT_DB_PASSWORD": url.password,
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
    return serve("java", work, cmd, env, port, "/actuator/health/readiness")


ALLOWED = {
    "principal": "GET",
    "authorize": "POST",
    "authorize-readable": "POST",
    "metrics": "GET",
    "feedback-snapshot": "POST",
    "video-context": "GET",
}


def observer(site, users, calls):
    """Count only the bridge method and source Agent. Reject publication even on an assertion failure."""

    @asynccontextmanager
    async def lifespan(app):
        async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
            app.state.client = client
            yield

    app = FastAPI(lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None)

    @app.api_route(
        "/{side}/api/internal/agent/{name:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"]
    )
    async def record(side: str, name: str, request: Request):
        auth = request.headers.get("authorization")
        if (
            side not in {"java", "python"}
            or ALLOWED.get(name) != request.method
            or auth not in {users.owner["Authorization"], users.other["Authorization"]}
        ):
            calls["publish" if name == "creator-publications" else "unexpected"] += 1
            return Response(status_code=403)
        calls[side, name] += 1
        result = await app.state.client.request(
            request.method,
            site + "/internal/agent/" + name,
            content=await request.body(),
            params=request.query_params,
            headers={"Authorization": auth, "Content-Type": "application/json"},
        )
        return Response(
            result.content,
            status_code=result.status_code,
            headers={"content-type": result.headers.get("content-type", "application/json")},
        )

    return app


@contextmanager
def staged(svc):
    """Hold a real persisted feedback result just before delivery. Never fake a service outcome."""
    ready = threading.Event()
    release = threading.Event()
    deliver = svc._deliver
    ids = []

    async def pause(p, rid, out, counter):
        if out.meta.get("feedbackRunId") == rid and not release.is_set():
            ids.append(rid)
            ready.set()
            async with asyncio.timeout(60):
                while not release.is_set():
                    await asyncio.sleep(0.025)
        return await deliver(p, rid, out, counter)

    def wait(rid):
        if not ready.wait(timeout=40) or ids != [rid]:
            raise RuntimeError("No matching feedback result awaiting delivery")

    with patch.object(svc, "_deliver", pause):
        try:
            yield wait, release.set
        finally:
            release.set()


def identity(site, headers, uid):
    response = httpx.get(site + "/internal/agent/principal", headers=headers, trust_env=False)
    data = response.raise_for_status().json()
    assert str(data["userId"]) == str(uid)
    tenant, user = data["tenantId"], str(uid)
    return SimpleNamespace(
        who=rollout.account(tenant, user), owner=Principal(tenant, user, "").owner, tenant=tenant, user=user
    )


@contextmanager
def fixture(args):
    with (
        tempfile.TemporaryDirectory(prefix="echo-r13-live-") as folder,
        patch.dict(os.environ, environment(), clear=True),
    ):
        root = Path(folder).resolve()
        jvm = check.compile_site(args.jdk_home, root, args.classpath_file)
        with (
            SessionRedis(args.redis_server, root, check.unused_port()) as broker,
            check.mysql(args.mysql_home, root) as (port, reader, sql),
            check.website(jvm, root, port, reader, sql, broker) as (site, password),
            private_mysql(args.mysql_home, root / "java") as (jdb, java_sql),
            private_mysql(args.mysql_home, root / "python") as (pdb, python_sql),
        ):
            version = sql("SELECT VERSION()")
            assert version == java_sql("SELECT VERSION()") == python_sql("SELECT VERSION()")
            info = dict(x.split(":", 1) for x in broker.command("INFO", "server").splitlines() if ":" in x)
            users = Users(site, password, broker)
            a, b = identity(site, users.other, 88), identity(site, users.owner, 43)
            today, days, counts = daily_probe.fixture(sql)
            calls = Counter()
            with serving(observer(site, users, calls)) as relay:
                app = build_app(
                    Settings(database=pdb, storage_normalized=True, bridge_url=relay + "/python/api")
                )
                with (
                    java_agent(args, root / "java", relay + "/java/api", jdb) as java,
                    serving(app) as python,
                ):
                    svc = app.state.service
                    assert (
                        svc.bridge.base_url
                        and svc.store.normalized
                        and not svc.model
                        and not svc.allow_publish
                    )
                    config = rollout.Config(f"sqlite+aiosqlite:///{root}/router.sqlite", site, java, python)
                    yield SimpleNamespace(
                        config=config,
                        users=users,
                        a=a,
                        b=b,
                        svc=svc,
                        calls=calls,
                        days=days,
                        counts=counts,
                        java_sql=java_sql,
                        python_sql=python_sql,
                        originals=originals(sql, today),
                        mysql=version,
                        redis=info["redis_version"],
                    )
            users.logout(43)
            users.logout(88)
            assert broker.command("DBSIZE") == "0"
    assert not root.exists() and broker.process is None
