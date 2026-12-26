"""Optional two successive offline deltas using real JAR writes and three disposable MySQL DBs."""

import asyncio
import os
import tempfile
from argparse import Namespace
from pathlib import Path
from uuid import UUID

import pytest
from test_java_cutover_site_v16 import _drain

from echoagent import java_cutover
from echoagent.contracts import AgentError

if os.getenv("ECHO_TEST_JAVA_AGENT_JAR"):

    def test_jdk_mysql_two_delta_cycles(monkeypatch):
        monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
        import java_migration_check as probe

        args = Namespace(
            jar=Path(os.environ["ECHO_TEST_JAVA_AGENT_JAR"]).resolve(strict=True),
            jdk_home=Path(os.environ["ECHO_TEST_JAVA_HOME"]).resolve(strict=True),
            mysql_home=Path(os.environ["ECHO_TEST_STORAGE_MYSQL_HOME"]).resolve(strict=True),
        )
        with tempfile.TemporaryDirectory(prefix="java-delta-") as temp:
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

            def call(action, **kwargs):
                return asyncio.run(
                    java_cutover.run(
                        action, dsn, current, target, baseline=baseline, object_dir=objects, **kwargs
                    )
                )

            with probe.java(args, root / "java", password, port) as c:
                data = probe.populate(c, sql)
                _drain(sql)
                probe.cli("migrate", dsn, current, objects)
                baseline = asyncio.run(java_cutover.run("baseline", dsn, current, object_dir=objects))[
                    "baseline"
                ]
                previous = call("stage")["review"]
                snapshots = [snap for snap, _ in data["runs"].values()]
                report = UUID(snapshots[-1]["runId"])
                untouched = f"SELECT updated_at FROM echo_runs_v2 WHERE run_id='{report}'"
                stamp = target_sql(untouched)

                # A continuation advances the session header, not the old event logs.
                body = dict(message="查询视频1001昨天的弹幕数", sessionId=snapshots[0]["sessionId"])
                response = c.post(probe.BASE + "/runs", json=body, headers=probe.key())
                snap, _ = probe.terminal(c, response.raise_for_status())
                assert snap["status"] == "SUCCEEDED" and snap["turnSeq"] == 3
                _drain(sql)
                first = call("sync", previous=previous)
                assert first["writes"]["runs_added"] == 1
                assert first["writes"]["runs_updated"] == 2
                assert first["review"] == call("recover")["review"]
                assert target_sql(untouched) == stamp

                entry = data["memory"][probe.BASE + "/memories"][0]
                c.delete(
                    probe.BASE + "/memories/" + entry["id"],
                    params={"expectedVersion": entry["version"]},
                    headers=probe.key(),
                ).raise_for_status()
                _drain(sql)

            original = probe.manifest(objects)
            second = call("sync", previous=first["review"])
            assert second["writes"]["documents_removed"] == 1
            assert second["writes"]["documents_added"] == 1
            assert second["writes"]["runs_updated"] == 0
            assert second["review"] != first["review"]
            with pytest.raises(AgentError, match=java_cutover.CANDIDATE_CHANGED):
                call("sync", previous=first["review"])
            assert not any(call("sync", previous=second["review"])["writes"].values())
            assert call("check", approve=second["review"])["verified"]
            result = probe.cli("verify", dsn, target, objects)
            assert result["counts"]["runs"] == 4 and result["counts"]["tombstones"] == 2
            assert target_sql(untouched) == stamp
            assert current_sql("SELECT COUNT(*) FROM echo_runs_v2") == "3"
            assert probe.manifest(objects) == original
            # Simulate an unaccounted physical write, leaving all JSON untouched.
            target_sql("UPDATE echo_runs_v2 SET updated_at='late' LIMIT 1")
            with pytest.raises(AgentError, match=java_cutover.CANDIDATE_CHANGED):
                call("sync", previous=second["review"])
