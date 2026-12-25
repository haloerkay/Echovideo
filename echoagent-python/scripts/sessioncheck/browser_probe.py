"""Exercise the Vue assistant against the isolated business stack, with no demo identity."""

import asyncio
import json
import re
import socket
import subprocess
from datetime import datetime
from pathlib import Path

import httpx
import uvicorn
from fastapi import HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings

if __package__:
    from .daily_probe import fixture
else:
    from daily_probe import fixture

RUNNER = Path(__file__).resolve().parents[1] / "browsercheck/metrics.cjs"


def application(url, password, dist, secrets, *, on_login=None, model=None):
    page = (dist / "index.html").read_text(encoding="utf-8")
    if "/static/js/" not in page or "/EchoVideo/static/" in page:
        raise ValueError("Expected the regular Vue build")
    page = re.sub(r'<link[^>]*href="https?://[^"]+"[^>]*>', "", page)
    api = build_app(Settings(bridge_url=url, **(model or {})))
    api.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])

    @api.post("/api/user/loginPassword")
    async def login(body: dict):
        users = (43, 88) if on_login and not model else (43,)
        uid = next(
            (u for u in users if body == {"account": f"user{u}@example.org", "password": password}), None
        )
        if uid is None:
            raise HTTPException(403)
        async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
            response = await client.post(url + "/user/loginPassword", json=body)
        result = response.raise_for_status().json()
        assert str(result["data"]["userId"]) == str(uid)
        secrets.add(result["data"]["token"])
        if on_login:
            await on_login(uid, result["data"]["token"])
        return result

    @api.get("/agent")
    async def entry():
        return HTMLResponse(
            page, headers={"Content-Security-Policy": "connect-src 'self'; frame-ancestors 'none'"}
        )

    api.mount("/static", StaticFiles(directory=dist / "static"))
    if on_login:
        api.add_api_route("/", entry, methods=["GET"])
    return api


async def exercise(url, password, dist, days, counts):
    secrets = {password}
    config = uvicorn.Config(application(url, password, dist, secrets), access_log=False, log_level="warning")
    server = uvicorn.Server(config)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(20):
                while not server.started:
                    if task.done():
                        raise RuntimeError("Browser probe server failed to start")
                    await asyncio.sleep(0.05)
            # Use stdin rather than command-line arguments for the temporary login.
            result = await asyncio.to_thread(
                subprocess.run,
                ["node", RUNNER, "--business"],
                input=json.dumps(dict(origin=origin, password=password, days=days, counts=counts)).encode(),
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=180,
            )
            if any(secret.encode() in result.stdout + result.stderr for secret in secrets):
                raise RuntimeError("Refusing browser output containing credentials")
            if result.returncode not in (0, 1) or not result.stdout:
                raise RuntimeError(f"Playwright failed: {result.stderr.decode(errors='replace')[:450]}")
            report = json.loads(result.stdout)
            assert len(secrets) > 1 and report["mode"] == "business" and report["total"] > 0
            return report
        finally:
            server.should_exit = True
            await task


def verify_browser(url, sql, password, dist, redis):
    today, days, counts = fixture(sql)
    report = asyncio.run(exercise(url, password, dist.resolve(), days, counts))
    assert datetime.now(SHANGHAI).date() == today, "Repeat the run after Shanghai midnight"
    return {
        "sessions": "redis" if redis else "in_memory_double",
        "days": days,
        "sql_counts": counts,
        **report,
    }
