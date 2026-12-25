"""Safety of the optional Redis probe. Real Spring/MySQL/Redis runs are checked separately."""

from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def module(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sessioncheck import redis_probe

    return redis_probe


@pytest.fixture
def fixture(module, monkeypatch, tmp_path):
    monkeypatch.setenv("REDISCLI_AUTH", "external-password")
    monkeypatch.setenv("REDIS_HOST", "outside.invalid")
    server = tmp_path / "redis-server"
    server.touch()
    (tmp_path / "redis-cli").touch()
    return module.SessionRedis(server, tmp_path, 24680)


def test_missing_cli_does_not_silently_run_mock(module, tmp_path):
    server = tmp_path / "redis-server"
    server.touch()
    with pytest.raises(FileNotFoundError, match="redis-cli"):
        module.SessionRedis(server, tmp_path, 24680)


@pytest.mark.parametrize("invalid", ["pid", "port", "bind", "directory", "nonempty"])
def test_redis_rejects_foreign_or_dirty_instance(module, fixture, monkeypatch, invalid):
    stopped = []
    proc = SimpleNamespace(
        pid=123, poll=lambda: None, terminate=lambda: stopped.append(123), wait=lambda timeout: 0
    )

    def launch(args, *, env, stdout, **kwargs):
        assert fixture.password not in str(args) and "REDIS_HOST" not in env and "REDISCLI_AUTH" not in env
        stdout.write(b"Ready to accept connections")
        stdout.flush()
        return proc

    def inspect(*args):
        pid = 124 if invalid == "pid" else 123
        port = 24681 if invalid == "port" else 24680
        return {
            ("INFO", "server"): f"process_id:{pid}\ntcp_port:{port}",
            ("CONFIG", "GET", "bind"): "bind\n" + ("0.0.0.0" if invalid == "bind" else "127.0.0.1"),
            ("CONFIG", "GET", "dir"): "dir\n"
            + ("other" if invalid == "directory" else str(fixture.root.resolve())),
            ("DBSIZE",): "1" if invalid == "nonempty" else "0",
        }[args]

    monkeypatch.setattr(module.subprocess, "Popen", launch)
    monkeypatch.setattr(fixture, "command", inspect)
    with pytest.raises(RuntimeError, match="Unexpected Redis"):
        fixture.start()
    assert stopped == [123] and fixture.process is None


@pytest.mark.parametrize(("value", "ttl"), [("wrong", "1500"), ("present", "-1"), ("present", "-2")])
def test_redis_requires_matching_live_session(fixture, monkeypatch, value, ttl):
    monkeypatch.setattr(fixture, "command", lambda op, uid: {"GET": value, "PTTL": ttl}[op])
    with pytest.raises(AssertionError) as exc:
        fixture.verify_session(43, {"Authorization": "Bearer present"})
    assert value not in str(exc.value)


def test_commands_do_not_outlive_redis_child(fixture):
    with pytest.raises(RuntimeError, match="not running"):
        fixture.expire_session(43)


@pytest.mark.parametrize(
    ("listener", "matches"),
    [
        (b"TCP 127.0.0.1:24680 0.0.0.0:0 LISTENING 123", True),
        (b"TCP 127.0.0.1:24680 0.0.0.0:0 LISTENING 9123", False),
        (b"TCP 0.0.0.0:24680 0.0.0.0:0 LISTENING 123", False),
        (b"TCP 127.0.0.1:24681 0.0.0.0:0 LISTENING 123", False),
        (b"TCP 127.0.0.1:24680 127.0.0.1:46000 ESTABLISHED 123", False),
    ],
)
def test_windows_redis_verifies_listener_not_the_virtual_posix_pid(
    module, monkeypatch, tmp_path, listener, matches
):
    monkeypatch.setenv("SystemRoot", str(tmp_path))

    def netstat(args, **kwargs):
        assert args[0] == tmp_path / "System32" / "netstat.exe"
        assert args[1:] == ["-ano", "-p", "tcp"]
        return b"Active Connections\r\n\r\n" + listener + b"\r\n"

    monkeypatch.setattr(module.subprocess, "check_output", netstat)
    assert module._windows_listener("24680", 123) is matches
