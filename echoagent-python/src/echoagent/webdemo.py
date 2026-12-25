"""Local-only showcase: the original production Vue build talks to the real Python graph."""

import argparse
import os
import re
from pathlib import Path

import uvicorn
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .app import build_app
from .config import Settings
from .local_provider import demo_options

# A fixed demonstration identity on a dedicated origin. Never replace a real website login.
INIT = """<script>
const key = 'TIANMU_USER';
const raw = localStorage.getItem(key);
let previous;
try { previous = JSON.parse(raw); } catch {}
if (raw && previous?.token !== 'demo') {
  document.addEventListener('DOMContentLoaded', () => {
    document.body.textContent = '此端口已有其他登录记录，请用独立浏览器窗口或更换演示端口。';
  });
} else {
  localStorage.setItem(key, JSON.stringify({
    token:'demo',tenantId:'demo',userId:'10001',nickname:'本地演示',coinCount:0
  }));
}
</script>"""


def application(dist, *, require_visual=False, local_port=None, model=None, structured=False, web_port=8210):
    if any(k.startswith("ECHO_") and v for k, v in os.environ.items()):
        raise ValueError("The local demo requires an isolated ECHO_* environment")
    root = Path(dist).resolve()
    page = (root / "index.html").read_text(encoding="utf-8")
    if "/static/js/" not in page or "/EchoVideo/static/" in page:
        raise ValueError("Use the regular Vue build, not the Pages build")
    # Omit third-party stylesheets so no remote assets are needed for the demo.
    page = re.sub(r'<link[^>]*href="https?://[^"]+"[^>]*>', "", page)
    page = page.replace("<head>", "<head>" + INIT, 1).replace(
        "<title>EchoVideo</title>", "<title>本地演示 · EchoVideo</title>"
    )
    options = demo_options(local_port, model, structured, web_port)
    api = build_app(Settings(feedback_require_visual=require_visual, **options))
    api.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @api.get("/", include_in_schema=False)
    async def home():
        return RedirectResponse("/agent")

    @api.get("/agent", include_in_schema=False)
    @api.get("/trace", include_in_schema=False)
    async def entry():
        return HTMLResponse(
            page,
            headers={
                "Content-Security-Policy": "connect-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
            },
        )

    @api.post("/api/user/online", include_in_schema=False)
    async def heartbeat():
        return {"code": 200, "data": {"coinCount": 0, "rewarded": False}}

    api.mount("/", StaticFiles(directory=root))
    return api


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dist", type=Path)
    parser.add_argument("--port", type=int, default=8210)
    parser.add_argument("--require-visual", action="store_true")
    parser.add_argument("--local-port", type=int)
    parser.add_argument("--model")
    parser.add_argument("--structured", action="store_true")
    args = parser.parse_args()
    for key in list(os.environ):
        if key.startswith("ECHO_"):
            del os.environ[key]
    uvicorn.run(
        application(
            args.dist,
            require_visual=args.require_visual,
            local_port=args.local_port,
            model=args.model,
            structured=args.structured,
            web_port=args.port,
        ),
        host="127.0.0.1",
        port=args.port,
        access_log=False,
    )
