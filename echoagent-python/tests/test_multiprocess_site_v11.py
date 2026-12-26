"""R11 fail-closed gates and SQL/Redis oracles, independent of local daemons."""

import hashlib
import shutil
import sys
from datetime import date
from pathlib import Path

import pytest


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import multiprocess_site_check as probe

    return probe


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("ECHO_MODE", "demo"),
        ("ECHO_ALLOW_PUBLISH", "1"),
        ("ECHO_BRIDGE_URL", "http://site.example/api"),
        ("ECHO_DATABASE", "sqlite+aiosqlite:///tmp"),
        ("ECHO_SSE_REDIS_URL", "redis://127.0.0.1@another.example:6380"),
    ],
)
def test_reject_external_and_wrong_role(probe, field, bad):
    from multiprocess_site_child import isolated

    env = dict(
        ECHO_MODE="business",
        ECHO_ALLOW_PUBLISH="0",
        ECHO_BRIDGE_URL="http://127.0.0.1:3010/api",
        ECHO_DATABASE="mysql+asyncmy://127.0.0.1:3307/bridgecheck",
        ECHO_SSE_REDIS_URL="redis://127.0.0.1:6380",
    )
    assert isolated("worker2", "worker", env)
    assert not isolated("api2", "worker", env)
    assert not isolated("worker2", "worker", {**env, field: bad})


def test_no_overwrite(probe, monkeypatch, tmp_path):
    out = tmp_path / "previous.json"
    out.write_text("unchanged", encoding="ascii")
    args = ["check", "--jdk-home", "j", "--mysql-home", "m", "--redis-server", "r", "--output", str(out)]
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(SystemExit) as stopped:
        probe.main()
    assert stopped.value.code == 2 and out.read_text(encoding="ascii") == "unchanged"


def test_role_certificates(probe, tmp_path):
    exe = shutil.which("openssl")
    if not exe:
        pytest.skip("Local OpenSSL required for certificate generation")
    probe.certificates(tmp_path, exe)
    assert not (tmp_path / "ca.key").exists()
    for role in ("api", "worker"):
        folder = tmp_path / role
        assert {file.name for file in folder.iterdir()} == {"ca.pem", f"{role}.pem", f"{role}.key"}
        assert (folder / "ca.pem").read_bytes() == (tmp_path / "ca.pem").read_bytes()


@pytest.mark.parametrize(
    "override",
    [
        {"ref": "a" * 63},
        {"port": True},
        {"port": 80},
        {"port": 65536},
        {"kind": "feedback"},
        {"body": "unexpected"},
        {"owner": "a"},
        {"kind": None},
    ],
)
def test_route_is_metadata_only(probe, override):
    route = {"ref": "a" * 64, "kind": "run", "port": 50000}
    assert probe.route_only(route)
    assert not probe.route_only({**route, **override})


@pytest.mark.parametrize("inventory", ["", "runs;DROP TABLE runs", "events\nunsafe name"])
def test_table_inventory_validated_before_sql(probe, inventory):
    def sql(text):
        assert text == "SHOW TABLES", "Unsafe query"
        return inventory

    with pytest.raises(AssertionError, match="inventory"):
        probe.scan(sql, ["canary"])


def test_scan_does_not_send_or_echo_credentials(probe, capsys):
    value = "canary-do-not-log"

    def sql(text):
        assert value not in text
        if text == "SHOW TABLES":
            return "echo_runs_v2\necho_documents_v1"
        assert "echo_runs_v2" in text and "echo_documents_v1" in text
        return "column" + value

    assert probe.scan(sql, ["other"]) == 2
    with pytest.raises(AssertionError, match="Credential") as err:
        probe.scan(sql, [value])
    assert value not in str(err.value) and capsys.readouterr() == ("", "")


def test_wakeups_allow_duplicates_and_reordering_but_no_foreign_bytes(probe):
    keys = [("a", "one"), ("b", "two")]
    first, second = (hashlib.sha256(x).digest() for x in (b"a\0one", b"b\0two"))
    report = probe.verify_hints(keys, [second, first, second])
    assert report == dict(runs=2, frames=3, digest_bytes=32, unexpected_payloads=0)
    for bad in ([], [first], [first, second, b"canary"], [first, b"x" * 32], [first, second + b"\0"]):
        with pytest.raises(AssertionError, match="wakeups"):
            probe.verify_hints(keys, bad)


def test_sql_oracle_rejects_count_only_and_matches_redacted_originals(probe):
    rows = []
    pool = []
    for i in range(9):
        source = "COMMENT" if i < 5 else "DANMAKU"
        key = f"{source[0]}:{i}"
        text = "demo@example.com" if i == 2 else "plain"
        sent = "2026-11-03 22:11:55.500001"
        ms = "NULL" if i < 5 else "4200"
        rows.append("\t".join((key, source, text, sent, ms)))
        pool.append(
            dict(
                id=key,
                source=source,
                createdAt=sent + "+08:00",
                text="[email]" if i == 2 else text,
                playbackMs=None if ms == "NULL" else int(ms),
            )
        )

    def sql(text):
        assert "2026-11-04" in text and "INTERVAL 8 HOUR" in text
        return "\n".join(rows)

    expected = probe.originals(sql, date(2026, 11, 4))
    assert probe.matches(pool, expected)
    for mutation in (
        dict(id="x"),
        dict(text="wrong"),
        dict(playbackMs=4201),
        dict(source="COMMENT"),
        dict(createdAt="2026-11-03 22:11:55+08:00"),
    ):
        assert not probe.matches([*pool[:-1], {**pool[-1], **mutation}], expected)
