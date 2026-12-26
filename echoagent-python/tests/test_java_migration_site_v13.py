"""Offline launcher guards and opt-in demo,persistent integration against two MySQL instances."""

import os
import subprocess
import sys
from argparse import Namespace
from pathlib import Path

import pytest


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import java_migration_check

    return java_migration_check


def test_archive_requires_fresh_path(probe, monkeypatch, tmp_path):
    file = tmp_path / "archive.json"
    file.write_bytes(b"previous")
    monkeypatch.setattr(sys, "argv", ["check", "--jdk-home", ".", "--mysql-home", ".", "--output", str(file)])
    with pytest.raises(SystemExit) as invalid:
        probe.main()
    assert invalid.value.code == 2 and file.read_bytes() == b"previous"


@pytest.mark.parametrize(
    ("text", "reason"),
    [(b"JAVA_MIGRATION_INVALID", "JAVA_MIGRATION_INVALID"), (b"dsn: secret", "MIGRATION_PROCESS_FAILED")],
)
def test_cli_isolation_and_error_scrubbing(probe, monkeypatch, tmp_path, text, reason):
    monkeypatch.setenv("ECHO_MODEL_TOKEN", "never-inherit")
    monkeypatch.setenv("ECHO_ALLOW_PUBLISH", "1")

    def run(command, **options):
        env = options["env"]
        assert "ECHO_MODEL_TOKEN" not in env and "ECHO_ALLOW_PUBLISH" not in env
        assert env["ECHO_STORAGE_NORMALIZED"] == "1"
        assert env["ECHO_MIGRATION_SOURCE"] == "test-source" and env["ECHO_MIGRATION_TARGET"] == "test-target"
        assert env["ECHO_JAVA_OBJECT_DIR"] == str(tmp_path)
        assert command[1:] == ["-m", "echoagent.java_migration", "inspect"]
        return subprocess.CompletedProcess(command, 1, stderr=text)

    monkeypatch.setattr(probe.subprocess, "run", run)
    with pytest.raises(RuntimeError) as failure:
        probe.cli("inspect", "test-source", "test-target", tmp_path)
    assert str(failure.value) == "inspect " + reason


if os.getenv("ECHO_TEST_JAVA_AGENT_JAR"):

    def test_real_flyway_history_through_python_http(probe):
        args = Namespace(
            jar=Path(os.environ["ECHO_TEST_JAVA_AGENT_JAR"]).resolve(strict=True),
            jdk_home=Path(os.environ["ECHO_TEST_JAVA_HOME"]).resolve(strict=True),
            mysql_home=Path(os.environ["ECHO_TEST_STORAGE_MYSQL_HOME"]).resolve(strict=True),
        )
        report = probe.check_migration(args)
        assert report["cleanup"] and report["source_tables"] == 58
        assert report["counts"]["done"] == report["counts"]["runs"] == 3
        assert report["python"]["report_html"]
        assert report["not_drained"] == "JAVA_MIGRATION_NOT_DRAINED"
