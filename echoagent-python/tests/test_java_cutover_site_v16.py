"""Opt-in, offline JAR writer with three disposable MySQL instances."""

import json
import os
import subprocess
import sys
import tempfile
import time
from argparse import Namespace
from pathlib import Path


def _drain(sql):
    for _ in range(100):
        if sql("SELECT COUNT(*) FROM agent_outbox WHERE status='PENDING'") == "0":
            return
        time.sleep(0.1)
    raise AssertionError("Java outbox did not drain")


if os.getenv("ECHO_TEST_JAVA_AGENT_JAR"):

    def test_jdk_mysql_side_by_side_import(monkeypatch):
        monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
        import java_migration_check as probe

        args = Namespace(
            jar=Path(os.environ["ECHO_TEST_JAVA_AGENT_JAR"]).resolve(strict=True),
            jdk_home=Path(os.environ["ECHO_TEST_JAVA_HOME"]).resolve(strict=True),
            mysql_home=Path(os.environ["ECHO_TEST_STORAGE_MYSQL_HOME"]).resolve(strict=True),
        )
        with tempfile.TemporaryDirectory(prefix="java-cutover-") as temp:
            root = Path(temp).resolve()
            _exercise(probe, args, root)
        assert not root.exists()

    def _exercise(probe, args, root):
        home = args.mysql_home
        with (
            probe.source(home, root / "source") as (password, port, sql, dsn),
            probe.private_mysql(home, root / "current") as (current, current_sql),
            probe.private_mysql(home, root / "stage") as (target, target_sql),
        ):
            objects = root / "java/objects"

            def call(*commands, expected=None):
                result = subprocess.run(
                    [sys.executable, "-m", "echoagent.java_cutover", *commands],
                    cwd=probe.ROOT,
                    env={
                        **probe.environment(),
                        "ECHO_MIGRATION_SOURCE": dsn,
                        "ECHO_MIGRATION_CURRENT": current,
                        "ECHO_MIGRATION_TARGET": target,
                        "ECHO_JAVA_OBJECT_DIR": str(objects),
                    },
                    capture_output=True,
                    timeout=180,
                    stdin=subprocess.DEVNULL,
                    creationflags=probe.check.FLAGS,
                )
                error = result.stderr.decode(errors="replace").strip()
                if not (error.isidentifier() and error.isupper() and len(error) <= 72):
                    error = "CUTOVER_PROCESS_FAILED"
                if expected:
                    assert result.returncode and error == expected
                    return
                if result.returncode:
                    raise RuntimeError(error)
                return json.loads(result.stdout)

            with probe.java(args, root / "java", password, port) as c:
                probe.populate(c, sql)
                _drain(sql)
                report = probe.cli("migrate", dsn, current, objects)
                assert report["counts"]["runs"] == 3
                base = call("baseline")["baseline"]
                # Simulate one last authorized Java write between the two freezes.
                response = c.post(
                    probe.BASE + "/runs", json={"message": "查询视频1001昨天的弹幕数"}, headers=probe.key()
                )
                snap, events = probe.terminal(c, response.raise_for_status())
                assert snap["status"] == "SUCCEEDED"
                _drain(sql)
            original = probe.manifest(objects)
            delta = call("stage", "--baseline", base)
            assert not delta["verified"] and delta["counts"]["added"] >= len(events) + 3
            assert any(item["resource"] == "runs" and item["change"] == "added" for item in delta["items"])
            assert delta == call("stage", "--baseline", base)
            verified = call("check", "--baseline", base, "--approve", delta["review"])
            assert verified == dict(delta, verified=True)
            assert target_sql("SELECT COUNT(*) FROM echo_runs_v2") == "4"
            assert current_sql("SELECT COUNT(*) FROM echo_runs_v2") == "3"
            assert probe.manifest(objects) == original
            # A late write in the old destination must invalidate even an approved receipt.
            current_sql("UPDATE echo_runs_v2 SET version=version+1 LIMIT 1")
            call(
                "check",
                "--baseline",
                base,
                "--approve",
                delta["review"],
                expected="JAVA_CUTOVER_BASELINE_CHANGED",
            )
