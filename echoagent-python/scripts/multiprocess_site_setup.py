"""Disposable, loopback-only R11 site, mTLS processes and Redis observer."""

import asyncio
import hashlib
import re
import shutil
import subprocess
import sys
from contextlib import ExitStack, asynccontextmanager, contextmanager

from multiprocess_check import terminate
from multiprocess_scale import ROOT, environment
from sessioncheck import check

from echoagent import sse_broker as wire


def certificates(root, executable):
    """One-use local CA. Supply each role with only its own key and leaf."""
    conf = root / "tls.cnf"
    conf.write_text(
        "[req]\ndistinguished_name=subject\n[subject]\n[ca]\n"
        "basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n"
        "[api]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=digitalSignature\n"
        "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1\n"
        "[worker]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=digitalSignature\n"
        "extendedKeyUsage=clientAuth\n",
        encoding="ascii",
    )

    def run(*args):
        subprocess.run(
            [executable, *args],
            cwd=root,
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            creationflags=check.FLAGS,
            env={**environment(), "OPENSSL_CONF": str(conf)},
        )

    req = "req -nodes -newkey ec -pkeyopt ec_paramgen_curve:P-256".split()
    run(
        *req,
        "-x509",
        "-days",
        "1",
        "-subj",
        "/CN=r11-local-ca",
        "-extensions",
        "ca",
        "-keyout",
        "ca.key",
        "-out",
        "ca.pem",
    )
    for serial, role in enumerate(("api", "worker"), 2):
        folder = root / role
        folder.mkdir(mode=0o700)
        shutil.copyfile(root / "ca.pem", folder / "ca.pem")
        key = folder / f"{role}.key"
        run(*req, "-new", "-subj", f"/CN={role}", "-keyout", key, "-out", f"{role}.csr")
        key.chmod(0o600)
        run(
            "x509",
            "-req",
            "-days",
            "1",
            "-in",
            f"{role}.csr",
            "-out",
            folder / f"{role}.pem",
            "-CA",
            "ca.pem",
            "-CAkey",
            "ca.key",
            "-set_serial",
            str(serial),
            "-extfile",
            conf.name,
            "-extensions",
            role,
        )
    (root / "ca.key").unlink()


@contextmanager
def processes(root, db, broker, site):
    env = {
        **environment(),
        "ECHO_MODE": "business",
        "ECHO_BRIDGE_URL": site,
        "ECHO_DATABASE": db,
        "ECHO_ALLOW_PUBLISH": "0",
        "ECHO_STORAGE_NORMALIZED": "1",
        "ECHO_STORAGE_POOLED": "1",
        "ECHO_WORKER_LEASES": "1",
        "ECHO_SSE_REDIS_URL": f"redis://:{broker.password}@127.0.0.1:{broker.port}",
    }
    (root / "isolated-business").touch()
    children, addresses = {}, {}
    with ExitStack() as stack:
        for label in ("api1", "api2", "worker1", "worker2"):
            role = label[:-1]
            port = check.unused_port()
            if role == "api":
                addresses[label] = f"http://127.0.0.1:{port}"
            log = stack.enter_context((root / f"{label}.log").open("wb"))
            child = subprocess.Popen(
                [sys.executable, ROOT / "scripts/multiprocess_site_child.py"],
                env={
                    **env,
                    "ECHO_PROCESS_ROLE": role,
                    "ECHO_WORKER_TLS_DIR": str(root / role),
                    "PROBE_LABEL": label,
                    "PROBE_PORT": str(port),
                },
                cwd=root,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=check.FLAGS,
            )
            stack.callback(terminate, child)
            children[label] = child
            # The first API owns fresh schema bootstrap.
            if role == "api":
                check.wait_for(child, (root / f"ready-{label}").is_file, label)
        for label, child in children.items():
            check.wait_for(child, (root / f"ready-{label}").is_file, label)
        assert len({p.pid for p in children.values()}) == 4
        yield children, addresses
    assert all(p.poll() is not None for p in children.values())


@asynccontextmanager
async def observer(broker):
    """Drain a bounded sample of all wakeups, including duplicates, up to UNSUBSCRIBE."""
    endpoint = wire._Endpoint("127.0.0.1", int(broker.port), False, (broker.password.encode(),))
    async with wire._connection(endpoint) as (reader, writer):
        async with asyncio.timeout(3):
            await wire._send(writer, b"SUBSCRIBE", wire.CHANNEL)
            assert await wire._line(reader) == b"*3"
            assert await wire._bulk(reader) == b"subscribe"
            assert await wire._bulk(reader) == wire.CHANNEL
            assert await wire._line(reader) == b":1"
        hints = []
        yield hints
        async with asyncio.timeout(5):
            await wire._send(writer, b"UNSUBSCRIBE", wire.CHANNEL)
            for _ in range(512):
                assert await wire._line(reader) == b"*3"
                kind = await wire._bulk(reader)
                assert await wire._bulk(reader) == wire.CHANNEL
                if kind == b"unsubscribe":
                    assert await wire._line(reader) == b":0"
                    break
                assert kind == b"message"
                hints.append(await wire._bulk(reader))
            else:
                raise AssertionError("Too many Redis frames")


def verify_hints(run_keys, hints):
    expected = {
        hashlib.sha256(owner.encode() + b"\0" + rid.encode("ascii")).digest() for owner, rid in run_keys
    }
    if not expected or set(hints) != expected:
        raise AssertionError("Unexpected or missing wakeups")
    return dict(frames=len(hints), runs=len(expected), digest_bytes=32, unexpected_payloads=0)


def scan(sql, secrets):
    """Never include credentials in SQL, exceptions or stdout."""
    tables = sql("SHOW TABLES").splitlines()
    if not tables or not all(re.fullmatch(r"[A-Za-z0-9_]+", table) for table in tables):
        raise AssertionError("Invalid table inventory")
    rows = sql(";".join(f"SELECT * FROM `{table}`" for table in tables))
    if not rows or not secrets or any(not value or value in rows for value in secrets):
        raise AssertionError("Credential check failed")
    return len(tables)
