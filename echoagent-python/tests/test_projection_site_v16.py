"""Opt-in. The reference planner and the source schema both come from the same JAR."""

import json
import os
import subprocess
import tempfile
import time
from argparse import Namespace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4
from zipfile import ZipFile

from echoagent import java_history, java_projections
from echoagent.message_visibility import HIDDEN

PROGRAM = """
import java.nio.file.*;
import java.util.*;
import com.fasterxml.jackson.databind.*;
import com.tianmu.agent.memory.CompactionPlanner;
import com.tianmu.agent.core.MemoryTypes;
class ReferencePlan {
    public static void main(String[] args) throws Exception {
        var mapper = new ObjectMapper().findAndRegisterModules();
        var messages = mapper.readValue(Path.of("messages.json").toFile(), MemoryTypes.Message[].class);
        var lines = new ArrayList<String>();
        for (var numeric : new boolean[] {false, true}) {
            mapper.configure(SerializationFeature.WRITE_DATES_AS_TIMESTAMPS,numeric);
            var plan = new CompactionPlanner(mapper).plan(List.of(messages),512,32768);
            lines.add(plan.fingerprint() + " " + plan.inputBytes());
        }
        Files.write(Path.of("receipts"),lines);
    }
}
"""


def reference(work, args, probe, items):
    src = work / "ReferencePlan.java"
    src.write_text(PROGRAM, encoding="utf-8")
    (work / "messages.json").write_text(json.dumps(items), encoding="utf-8")
    libs = ["reference.jar"]
    prefix = "BOOT-INF/classes/"
    with ZipFile(args.jar) as archive, ZipFile(work / libs[0], "w") as classes:
        for name in archive.namelist():
            if name.startswith(prefix) and name.endswith(".class"):
                classes.writestr(name[len(prefix) :], archive.read(name))
            if name.startswith("BOOT-INF/lib/jackson-") and name.endswith(".jar"):
                path = work / Path(name).name
                path.write_bytes(archive.read(name))
                libs.append(path.name)
    subprocess.run(
        [args.jdk_home / "bin/java", "-cp", os.pathsep.join(libs), src],
        check=True,
        timeout=45,
        env=probe.environment(),
        cwd=work,
        creationflags=probe.check.FLAGS,
    )
    results = (work / "receipts").read_text(encoding="utf-8").splitlines()
    assert len(results) == 2
    for numeric, line in zip([False, True], results, strict=True):
        raw = java_projections._plan_bytes(items, numeric)
        assert line == f"{java_history.digest(raw)} {len(raw)}"
    return results[0].split()


def populate(probe, c, sql):
    yesterday = datetime.now(probe.SHANGHAI).date() - timedelta(days=1)
    sql(f"""REPLACE INTO demo_video_metric
    (tenant_id, video_id, metric_date, metric_name, metric_value, metric_version,
     source, data_as_of, timezone_name, is_complete, is_demo)
    VALUES ('demo',1001,'{yesterday}','bullet_count',512,'mysql-demo-v1',
            'mysql-demo-fixture',UTC_TIMESTAMP(6),'Asia/Shanghai',TRUE,TRUE)""")
    c.put(
        probe.BASE + "/memory-settings/automatic", json={"expectedVersion": 0, "enabled": False}
    ).raise_for_status()
    body = {"message": "查询视频1001昨天的弹幕数"}
    for _ in range(3):
        res = c.post(probe.BASE + "/runs", json=body, headers=probe.key()).raise_for_status()
        snap, _ = probe.terminal(c, res)
        assert snap["status"] == "SUCCEEDED"
        body["sessionId"] = str(UUID(snap["sessionId"]))
    for _ in range(100):
        if sql("SELECT COUNT(*) FROM agent_outbox WHERE status='PENDING'") == "0":
            return body["sessionId"], str(UUID(snap["runId"]))
        time.sleep(0.1)
    raise AssertionError("outbox did not drain")


def attach(work, args, probe, sql, sid, rid):
    raw = sql(f"""SELECT HEX(JSON_ARRAYAGG(JSON_OBJECT('id',message_id,'runId',run_id,'sequence',message_seq,
        'role',LOWER(role),'text',content,'at',DATE_FORMAT(created_at,'%Y-%m-%dT%H:%i:%s.%fZ'))))
        FROM agent_message WHERE session_id='{sid}' AND message_seq<=4""")
    rows = sorted(json.loads(bytes.fromhex(raw)), key=lambda m: m["sequence"])
    assert len(rows) == 4
    digest, size = reference(work, args, probe, rows)
    pid = str(uuid4())
    # The demo has no compaction model. Stage only a synthetic projection and
    # its edges over the four actual messages, never fabricate model usage.
    sql(f"""INSERT INTO agent_memory_projection(tenant_id,owner_user_id,projection_id,session_id,
       from_seq,through_seq,source_history_version,source_fingerprint,consent_epoch,erase_epoch,
       content_json,model_version,prompt_version,input_bytes,output_bytes,message_count,created_at,expires_at)
       SELECT tenant_id,owner_user_id,'{pid}',session_id,1,4,0,'{digest}',consent_epoch,erase_epoch,
       JSON_OBJECT('synopsis','discard-me'),'fixture','session-summary-v1',{int(size)},27,4,
       UTC_TIMESTAMP(6),DATE_ADD(UTC_TIMESTAMP(6),INTERVAL 1 HOUR)
       FROM agent_memory_run WHERE run_id='{rid}'""")
    sql(f"""INSERT INTO agent_memory_projection_member(tenant_id,owner_user_id,projection_id,message_id,run_id,source_hash)
       SELECT tenant_id,owner_user_id,'{pid}',message_id,run_id,content_sha256 FROM agent_message
       WHERE session_id='{sid}' AND message_seq<=4""")
    sql(f"""UPDATE agent_memory_run SET pending_json=JSON_OBJECT('compaction_refs',JSON_ARRAY('{pid}'))
              WHERE run_id='{rid}'""")


if os.getenv("ECHO_TEST_JAVA_AGENT_JAR"):

    def test_original_planner_and_dual_mysql(monkeypatch):
        monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
        import java_migration_check as probe

        args = Namespace(
            jar=Path(os.environ["ECHO_TEST_JAVA_AGENT_JAR"]).resolve(strict=True),
            jdk_home=Path(os.environ["ECHO_TEST_JAVA_HOME"]).resolve(strict=True),
            mysql_home=Path(os.environ["ECHO_TEST_STORAGE_MYSQL_HOME"]).resolve(strict=True),
        )
        with tempfile.TemporaryDirectory(prefix="projection-") as tmp:
            work = Path(tmp).resolve()
            with probe.source(args.mysql_home, work / "src") as (pw, port, sql, dsn):
                with probe.java(args, work / "java", pw, port) as c:
                    sid, rid = populate(probe, c, sql)
                attach(work, args, probe, sql, sid, rid)
                with probe.private_mysql(args.mysql_home, work / "dst") as (target, _):
                    objects = work / "java/objects"
                    stats = probe.cli("migrate", dsn, target, objects)
                    assert stats["counts"]["projections"] == 1 and stats["counts"]["projection_members"] == 4
                    assert stats == probe.cli("verify", dsn, target, objects)
                    with (
                        patch.dict(
                            os.environ, {**probe.environment(), "ECHO_MEMORY_ENABLED": "1"}, clear=True
                        ),
                        probe.TestClient(
                            probe.build_app(probe.Settings(database=target, storage_normalized=True)),
                            headers=probe.AUTH,
                        ) as c,
                    ):
                        url = probe.BASE + f"/sessions/{sid}/messages"
                        page = c.get(url).raise_for_status().json()
                        assert len(page) == 6 and HIDDEN not in str(page) and "discard-me" not in str(page)
                        assert c.get(url, headers=probe.BOB).status_code == 404
                        paths = [probe.BASE + f"/runs/{rid}" + suffix for suffix in ("", "/events")]
                        for path in paths:
                            assert c.get(path).status_code == 200
                            assert c.get(path, headers=probe.BOB).status_code == 404
                        c.patch(
                            probe.BASE + "/memory-settings", json=dict(mode="OFF", expectedVersion=1)
                        ).raise_for_status()
                        assert c.get(url).raise_for_status().json()[-1]["text"] == HIDDEN
                        for path in paths:
                            blocked = c.get(path)
                            assert blocked.status_code == 409
                            assert blocked.json()["code"] == "MEMORY_CONTEXT_CHANGED"
                # Let the original service perform its own invalidation, including
                # the eraseOwner SQL. Re-enabling must not revive the old chain.
                with probe.java(args, work / "java-revoke", pw, port) as java:
                    for version, mode in enumerate(("OFF", "ON"), 1):
                        java.patch(
                            probe.BASE + "/memory-settings", json=dict(mode=mode, expectedVersion=version)
                        ).raise_for_status()
                assert (
                    sql(
                        "SELECT COUNT(*) FROM agent_memory_projection WHERE status='INVALID' AND JSON_LENGTH(content_json)=0"
                    )
                    == "1"
                )
                with probe.private_mysql(args.mysql_home, work / "retired") as (target, _):
                    stats = probe.cli("migrate", dsn, target, objects)
                    assert stats["counts"]["retired_projections"] == 1
                    assert stats == probe.cli("verify", dsn, target, objects)
                    with (
                        patch.dict(
                            os.environ, {**probe.environment(), "ECHO_MEMORY_ENABLED": "1"}, clear=True
                        ),
                        probe.TestClient(
                            probe.build_app(probe.Settings(database=target, storage_normalized=True)),
                            headers=probe.AUTH,
                        ) as c,
                    ):
                        assert c.get(url).raise_for_status().json()[-1]["text"] == HIDDEN
                        for path in paths:
                            assert c.get(path).status_code == 409
