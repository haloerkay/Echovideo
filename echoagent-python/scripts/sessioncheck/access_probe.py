"""One synthetic, read-only HTTP object for the website client when MinIO is unavailable."""

import hashlib
import secrets
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response

if __package__:
    from .media_probe import OBJECT, clips, serving, site_env
else:
    from media_probe import OBJECT, clips, serving, site_env


@dataclass
class Fixture:
    env: dict
    content: bytes
    replacement: bytes

    def upload(self, reverse=False):
        assert reverse and self.content != self.replacement
        self.content = self.replacement


def object_app(bucket, user, fixture):
    # Only the two generated clips are exposed. No filesystem, credentials or real S3 API.
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def check_client(request: Request, call_next):
        if f"Credential={user}/" not in request.headers.get("authorization", ""):
            return Response(status_code=403)
        return await call_next(request)

    @app.get(f"/{bucket}")
    @app.get(f"/{bucket}/")
    async def location(request: Request):
        if "location" not in request.query_params:
            raise HTTPException(404)
        return Response(
            '<LocationConstraint xmlns="http://s3.amazonaws.com/doc/2006-03-01/">us-east-1</LocationConstraint>',
            media_type="application/xml",
        )

    @app.api_route(f"/{bucket}/{OBJECT}", methods=["GET", "HEAD"])
    async def read_object():
        content = fixture.content
        return Response(
            content,
            media_type="video/mp4",
            headers={
                "ETag": '"' + hashlib.sha256(content).hexdigest() + '"',
                "Last-Modified": "Fri, 25 Dec 2026 00:00:00 GMT",
            },
        )

    return app


@contextmanager
def fixture_media(work, ffmpeg):
    original, replacement = clips(work, ffmpeg)
    user, bucket = secrets.token_hex(8), "fixture-" + secrets.token_hex(8)
    obj = Fixture({}, original.read_bytes(), replacement.read_bytes())
    with serving(object_app(bucket, user, obj)) as url:
        obj.env = site_env(work, user, secrets.token_hex(24), urlsplit(url).port, bucket)
        yield obj
