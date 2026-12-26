"""Optional Java/Jackson and two-database compatibility check. No inference."""

import json
import os
import subprocess
import tempfile
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import test_java_notes_v15 as sample

# Load NotesDocument from the configured application JAR, including its own
# Jackson dependencies. Do not rebuild or write inside the original checkout.
PROGRAM = """
import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.video.notes.NotesDocumentObjects;
import com.tianmu.agent.video.notes.NotesJob;
import java.nio.file.*;
class OriginalNotes {
    public static void main(String[] args) throws Exception {
        var json = new ObjectMapper();
        var envelope = json.readValue(Paths.get("fixture.json").toFile(), NotesDocumentObjects.Envelope.class);
        var doc = envelope.document();
        doc.requirePublishable(envelope.quality(), envelope.qualityPolicyDigest());
        var policy = new NotesJob.Policy("zh", "1", "analysis", "generation", 60000, 5000, 100000);
        var asset = doc.coverage().asset();
        var source = NotesJob.hash("demo", "1001", asset.sourceVersion(), "public", "1", "31000");
        var plan = NotesJob.sourcePlan(envelope.rootId(), 31000, policy, source);
        if (!NotesJob.hash(json.writeValueAsString(plan)).equals(envelope.planDigest()))
            throw new IllegalArgumentException("unexpected plan");
        byte[] body = json.writeValueAsBytes(envelope);
        Files.write(Paths.get("published.json"), body);
        String sha = java.util.HexFormat.of().formatHex(
            java.security.MessageDigest.getInstance("SHA-256").digest(body));
        String key = NotesJob.hash(envelope.rootId().toString(), "1", envelope.planDigest(), sha);
        Files.writeString(Paths.get("object.key"), "notes-" + key + ".json");
    }
}
"""


def original(work, args, probe):
    src = work / "OriginalNotes.java"
    src.write_text(PROGRAM, encoding="utf-8")
    expected = sample.envelope()
    (work / "fixture.json").write_text(json.dumps(expected), encoding="utf-8")
    libs = ["agent-classes.jar"]
    prefix = "BOOT-INF/classes/"
    with ZipFile(args.jar) as jar, ZipFile(work / libs[0], "w") as classes:
        for name in jar.namelist():
            if name.startswith(prefix) and name.endswith(".class"):
                classes.writestr(name[len(prefix) :], jar.read(name))
            if name.startswith(
                (
                    "BOOT-INF/lib/jackson-core-",
                    "BOOT-INF/lib/jackson-databind-",
                    "BOOT-INF/lib/jackson-annotations-",
                )
            ) and name.endswith(".jar"):
                path = work / Path(name).name
                path.write_bytes(jar.read(name))
                libs.append(path.name)
    subprocess.run(
        [args.jdk_home / "bin/java", "-cp", os.pathsep.join(libs), src],
        cwd=work,
        env=probe.environment(),
        check=True,
        timeout=45,
        creationflags=probe.check.FLAGS,
    )
    raw = (work / "published.json").read_bytes()
    assert json.loads(raw) == expected
    return raw, (work / "object.key").read_text(encoding="utf-8")


def _literal(v):
    # Only the fixed synthetic schema and test records below reach the local fixture CLI.
    if v is None:
        return "NULL"
    if isinstance(v, int):
        return str(v)
    s = json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v
    return "CONVERT(0x" + s.encode().hex() + " USING utf8mb4)"


def populate(objects, sql, raw, key):
    objects.mkdir(exist_ok=True)
    data = sample.tables(objects, json.loads(raw))
    pub = data["video_notes_document"][0]
    pub["reference_json"].update(objectKey=key, bytes=len(raw), sha256=sample.h.digest(raw))
    (objects / key).write_bytes(raw)
    pub["summary_work_id"] = "20000000-0000-0000-0000-000000000001"
    job = data["video_notes_job"][0]
    job["deadline_at"] = "2026-12-27 00:00:00"
    job["request_json"]["deadline"] = "2026-12-27T00:00:00Z"
    for name, rows in data.items():
        for row in rows:
            values = ",".join(map(_literal, row.values()))
            sql(f"INSERT INTO agent_{name} ({','.join(row)}) VALUES ({values})")


if os.getenv("ECHO_TEST_JAVA_AGENT_JAR"):

    def test_java_envelope_and_persistent_aliases(monkeypatch):
        monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
        import java_migration_check as probe

        args = Namespace(
            jar=Path(os.environ["ECHO_TEST_JAVA_AGENT_JAR"]).resolve(strict=True),
            jdk_home=Path(os.environ["ECHO_TEST_JAVA_HOME"]).resolve(strict=True),
            mysql_home=Path(os.environ["ECHO_TEST_STORAGE_MYSQL_HOME"]).resolve(strict=True),
        )
        with tempfile.TemporaryDirectory(prefix="java-notes-") as work:
            _exercise(Path(work), args, probe)

    def _exercise(tmp_path, args, probe):
        raw, key = original(tmp_path, args, probe)
        with probe.source(args.mysql_home, tmp_path / "source") as (password, port, sql, dsn):
            with probe.java(args, tmp_path / "java", password, port):
                assert (
                    sql("SELECT COUNT(*) FROM flyway_schema_history WHERE success=1 AND type='SQL'") == "36"
                )
            objects = tmp_path / "java/objects"
            populate(objects, sql, raw, key)
            before = probe.manifest(objects)
            with probe.private_mysql(args.mysql_home, tmp_path / "target") as (target, _):
                res = probe.cli("migrate", dsn, target, objects)
                assert res == probe.cli("verify", dsn, target, objects)
                assert res["counts"]["notes_bindings"] == 2
                assert res["counts"]["notes_documents"] == res["counts"]["notes_jobs"] == 1
                with (
                    patch.dict(os.environ, probe.environment(), clear=True),
                    probe.TestClient(
                        probe.build_app(probe.Settings(database=target, storage_normalized=True)),
                        headers=probe.AUTH,
                    ) as c,
                ):
                    path = probe.BASE + "/" + sample.DOC
                    assert c.get(path).raise_for_status().json() == sample.envelope()["document"]
                    assert c.get(path, headers=probe.BOB).status_code == 403
                    for alias in ("original-0", "original-1"):
                        response = c.post(
                            probe.BASE + "/" + sample.PATH,
                            json={"sourceVersion": sample.SOURCE},
                            headers={"Idempotency-Key": alias},
                        )
                        assert response.status_code == 202 and response.json()["jobId"] == sample.JID
                assert probe.manifest(objects) == before
