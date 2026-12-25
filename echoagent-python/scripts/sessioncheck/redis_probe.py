"""Isolated Redis for sessioncheck. Only the server started here can receive fixture commands."""

import os
import secrets
import subprocess
import time
from pathlib import Path

HOST = "127.0.0.1"


class SessionRedis:
    """Redis CLI is used solely as an independent observer and to shorten one synthetic TTL."""

    def __init__(self, server: Path, work: Path, port: int):
        self.server = server.resolve(strict=True)
        self.cli = self.server.with_name("redis-cli" + self.server.suffix)
        if not self.cli.is_file():
            raise FileNotFoundError("Expected redis-cli beside redis-server")
        self.root = work / "redis"
        self.root.mkdir(mode=0o700)
        self.port = str(port)
        self.password = secrets.token_hex(32)
        self.config = self.root / "redis.conf"
        self.config.write_text(
            f"bind {HOST}\nport {self.port}\nprotected-mode yes\nrequirepass {self.password}\n"
            'save ""\nappendonly no\ndaemonize no\ndir .\n',
            encoding="ascii",
        )
        self.config.chmod(0o600)
        self.process = None
        self.env = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL"}
        }

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    def site_env(self):
        return {"SITE_REDIS_PORT": self.port, "SITE_REDIS_PASSWORD": self.password}

    def start(self):
        if self.process is not None:
            raise RuntimeError("Session Redis already started")
        log = self.root / "redis.log"
        with log.open("wb") as output:
            self.process = subprocess.Popen(
                [self.server, self.config],
                cwd=self.root,
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        try:
            deadline = time.monotonic() + 15
            while b"Ready to accept connections" not in log.read_bytes():
                if self.process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Isolated Redis did not start")
                time.sleep(0.05)
            info = dict(
                line.split(":", 1) for line in self.command("INFO", "server").splitlines() if ":" in line
            )
            if (
                info.get("process_id") != str(self.process.pid)
                or info.get("tcp_port") != self.port
                or self.command("CONFIG", "GET", "bind").splitlines() != ["bind", HOST]
                or self.command("CONFIG", "GET", "dir").splitlines() != ["dir", str(self.root.resolve())]
                or self.command("DBSIZE") != "0"
            ):
                raise RuntimeError("Unexpected Redis instance")
            print(f"Redis {info['redis_version']} on loopback, empty private store")
        except BaseException:
            self.stop()
            raise

    def stop(self):
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process = None

    def command(self, *args):
        if self.process is None or self.process.poll() is not None:
            raise RuntimeError("Session Redis is not running")
        result = subprocess.run(
            [self.cli, "--raw", "-e", "-h", HOST, "-p", self.port, *args],
            env={**self.env, "REDISCLI_AUTH": self.password},
            cwd=self.root,
            capture_output=True,
            timeout=5,
        )
        if result.returncode:
            raise RuntimeError("Redis fixture command failed")
        return result.stdout.decode().rstrip("\r\n")

    def verify_session(self, uid, headers):
        # Avoid showing either value in assertion diagnostics.
        if self.command("GET", str(uid)) != headers["Authorization"].removeprefix("Bearer "):
            raise AssertionError("Redis value does not match the website session")
        ttl = int(self.command("PTTL", str(uid)))
        assert ttl > 0, "Session is absent or has no expiration"
        return ttl

    def expire_session(self, uid):
        key = str(uid)
        assert self.command("PEXPIRE", key, "200") == "1"
        deadline = time.monotonic() + 5
        while self.command("PTTL", key) != "-2":
            if time.monotonic() >= deadline:
                raise AssertionError("Session did not expire")
            time.sleep(0.05)
