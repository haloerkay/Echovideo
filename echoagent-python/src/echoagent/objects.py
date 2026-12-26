"""Private, per-run artifact bytes. SQL is the only source of visibility."""

import asyncio
import hashlib
import io
import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .contracts import AgentError
from .ledger import fingerprint, stamp
from .store import uninterrupted

LIMIT = 16 * 1024 * 1024


def _encode(content):
    return json.dumps(content, ensure_ascii=False, allow_nan=False).encode()


def verify_staged(artifacts, staged):
    """The object reference must describe precisely the validated, in-memory report."""
    if not isinstance(staged, list) or len(staged) != len(artifacts):
        raise AgentError("INVALID_ARTIFACT")
    for item, uploaded in zip(artifacts, staged):
        header = {k: v for k, v in item.items() if k != "content"}
        data = _encode(item["content"])
        if not isinstance(uploaded, dict):
            raise AgentError("INVALID_ARTIFACT")
        ref = uploaded.get("_private")
        if (
            not isinstance(ref, dict)
            or uploaded != {**header, "_private": ref}
            or ref.get("bytes") != len(data)
            or ref.get("sha") != hashlib.sha256(data).hexdigest()
        ):
            raise AgentError("INVALID_ARTIFACT")


class Files:
    def __init__(self, directory):
        self.path = Path(directory).resolve()
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.identity = "file:" + str(self.path)

    def put(self, key, data):
        path = self.path / key
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600), "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())

    def get(self, key):
        with os.fdopen(os.open(self.path / key, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), "rb") as stream:
            return stream.read(LIMIT + 1)

    def remove(self, key):
        (self.path / key).unlink(missing_ok=True)


class Bucket:
    def __init__(self, bucket):
        import urllib3
        from minio import Minio

        url = urlsplit(os.getenv("ECHO_S3_URL", ""))
        if (
            not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.path not in ("", "/")
            or not (
                url.scheme == "https"
                or url.scheme == "http"
                and url.hostname in ("localhost", "127.0.0.1", "::1")
            )
        ):
            raise ValueError("Invalid object storage endpoint")
        self.bucket = bucket
        self.identity = f"s3:{url.netloc}/{bucket}"
        self.client = Minio(
            url.netloc,
            access_key=os.environ["ECHO_S3_ACCESS_KEY"],
            secret_key=os.environ["ECHO_S3_SECRET_KEY"],
            secure=url.scheme == "https",
            http_client=urllib3.PoolManager(timeout=urllib3.Timeout(connect=4, read=15), retries=False),
        )

    def put(self, key, data):
        self.client.put_object(self.bucket, "echoagent/v2/" + key, io.BytesIO(data), len(data))

    def get(self, key):
        obj = self.client.get_object(self.bucket, "echoagent/v2/" + key)
        try:
            return obj.read(LIMIT + 1)
        finally:
            obj.close()
            obj.release_conn()

    def remove(self, key):
        self.client.remove_object(self.bucket, "echoagent/v2/" + key)


class Vault:
    def __init__(self, store, settings):
        self.store = store
        self.backend = None
        if settings.artifact_dir:
            self.backend = Files(settings.artifact_dir)
        if settings.s3_bucket:
            self.backend = Bucket(settings.s3_bucket)
        self.capacity = asyncio.Semaphore(4)
        self.delay = max(settings.timeout * 2, 3600)

    async def bind(self):
        current = await self.store.get("_", "schema", "objects")
        if self.backend:
            saved = {"backend": fingerprint(self.backend.identity)}
            if current is None:
                await self.store.put("_", "schema", "objects", saved)
            elif current != saved:
                raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
        elif current:
            raise AgentError("OBJECT_STORE_UNAVAILABLE", 503)

    async def io(self, method, *args):
        async with self.capacity:
            try:
                return await uninterrupted(asyncio.to_thread(method, *args))
            except Exception:
                raise AgentError("OBJECT_STORE_UNAVAILABLE", 503) from None

    async def upload(self, data, *, verify=False):
        """Reserve garbage collection before I/O. A later SQL commit pins the object."""
        if not 0 < len(data) <= LIMIT:
            raise AgentError("ARTIFACT_TOO_LARGE", 413)
        key = uuid4().hex
        await self.store.put(
            "_",
            "object_gc",
            key,
            {"after": (datetime.now(UTC) + timedelta(seconds=self.delay)).isoformat()},
        )
        try:
            await self.io(self.backend.put, key, data)
        except AgentError:
            # A private notes upload can lose its acknowledgment. Reconcile the
            # exact, immutable bytes without replaying either the PUT or the model.
            if not verify:
                raise
        if verify and await self.io(self.backend.get, key) != data:
            raise AgentError("CONTENT_RESULT_UNAVAILABLE", 503)
        return dict(key=key, bytes=len(data), sha=hashlib.sha256(data).hexdigest())

    async def stage(self, owner, rid, artifacts):
        if not self.backend:
            return artifacts
        staged = []
        for item in artifacts:
            header = {k: v for k, v in item.items() if k != "content"}
            ref = await self.upload(_encode(item["content"]))
            ref["binding"] = fingerprint([owner, rid, header])
            staged.append({**header, "_private": ref})
        return staged

    async def read(self, owner, rid, artifact):
        if "_private" not in artifact:
            return artifact
        item = dict(artifact)
        ref = item.pop("_private")
        if (
            not self.backend
            or not re.fullmatch("[0-9a-f]{32}", ref["key"])
            or ref["binding"] != fingerprint([owner, rid, item])
        ):
            raise AgentError("ARTIFACT_UNAVAILABLE", 503)
        data = await self.io(self.backend.get, ref["key"])
        if len(data) != ref["bytes"] or hashlib.sha256(data).hexdigest() != ref["sha"]:
            raise AgentError("ARTIFACT_UNAVAILABLE", 503)
        return {**item, "content": json.loads(data)}

    async def sweep(self):
        if self.backend:
            for key, ref in (await self.store.due("_", "object_gc", limit=256, rotate=True)).items():
                if not re.fullmatch("[0-9a-f]{32}", key) or datetime.fromisoformat(
                    ref["after"]
                ) > datetime.now(UTC):
                    continue
                try:
                    await self.io(self.backend.remove, key)
                except AgentError:
                    continue
                await self.store.delete("_", "object_gc", key)


async def enqueue_delete(tx, owner, rid):
    row = await tx.get(owner, "artifacts", rid)
    for item in (row or {}).get("items", []):
        if ref := item.get("_private"):
            await tx.put("_", "object_gc", ref["key"], {"after": stamp()})
