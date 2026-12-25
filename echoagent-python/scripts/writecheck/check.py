"""Run actual Java publication transactions in a fresh private database, never a supplied URL."""

import argparse
import os
import re
import runpy
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
shared = runpy.run_path(str(HERE.parent / "bridgecheck/check.py"))
PROJECT, SITE = shared["PROJECT"], shared["SITE"]
SOURCES = {
    "agentbridge": "CreatorPublication CreatorPublicationController BridgeException",
    "application": "DeletedBullets VideoLookup",
    "common": "DanmakuMetrics ErrorCode",
    "exception": "BusinessException ThrowUtils",
    "constants": "SnowflakeConstant",
    "mapper": "VideoMapper UserMapper CommentMapper VideoStatsMapper",
    "model/entity": "Comment Video VideoStats User",
    "model/dto/video": "CancelVideoActionRequest CreateCommentRequest",
    "model/dto/bullet": "SendBulletRequest",
    "model/vo/video": "CommentResponse CommentVideoResponse FavoriteVideoResponse VideoDetailsResponse VideoListResponse",
    "model/vo/user": "LoginResponse",
    "service": "CommentService VideoStatsService BulletIngestionService",
    "service/impl": "CommentServiceImpl VideoStatsServiceImpl",
}
VERSIONS = {
    **shared["DEPENDENCIES"],
    "3.5.12": "mybatis-plus-core mybatis-plus-annotation mybatis-plus-spring mybatis-plus-extension",
    "3.5.19": "mybatis",
    "3.0.4": "mybatis-spring",
    "5.7.17": "hutool-all",
    "1.18.30": "lombok",
    "2.1.1": "jakarta.annotation-api",
    "3.0.2": "jakarta.validation-api",
}


def compile_probe(args, work):
    wanted = {f"{name}-{version}.jar" for version, names in VERSIONS.items() for name in names.split()}
    jars = {p.name: p for root in args.maven_repo for p in root.rglob("*.jar") if p.name in wanted}
    if wanted - jars.keys():
        raise ValueError(f"Missing dependencies: {sorted(wanted - jars.keys())}")
    cp = os.pathsep.join(map(str, jars.values()))
    src = [
        SITE / directory / (name + ".java") for directory, names in SOURCES.items() for name in names.split()
    ]
    classes = work / "classes"
    classes.mkdir()
    subprocess.run(
        [
            args.jdk_home / "bin/javac",
            "-encoding",
            "UTF-8",
            "-processorpath",
            jars["lombok-1.18.30.jar"],
            "-cp",
            cp,
            "-d",
            classes,
            *src,
            *(HERE / "java").glob("*.java"),
        ],
        check=True,
        cwd=work,
    )
    return [
        args.jdk_home / "bin/java",
        f"-Djava.io.tmpdir={work}",
        "-cp",
        str(classes) + os.pathsep + cp,
        "WriteProbe",
    ]


def fixture(work, load, processor=None):
    schema = (PROJECT.parent / "EchoVideo/deploy/site/business-schema.sql").read_text(encoding="utf-8")
    statements = []
    for name in ("video", "user", "video_stats", "bullet", "comment", "deleted_bullet"):
        ddl = re.search(rf"CREATE TABLE IF NOT EXISTS `?{name}`? \(.*?;", schema, re.S)
        if not ddl:
            raise ValueError("Missing site schema for " + name)
        statements.append(ddl[0])
    pwd = processor or secrets.token_hex(24)
    fixture = work / "fixture.sql"
    fixture.write_text(
        "\n".join(statements)
        + """
        INSERT INTO `user`(user_id,nickname) VALUES(43,'作者'),(44,'其他用户');
        INSERT INTO video(video_id,user_id,duration,status) VALUES(1001,43,30,2);
        INSERT INTO video_stats(video_id) VALUES(1001);
        """
        + (
            ""
            if processor
            else f"""
        CREATE USER 'writer'@'127.0.0.1' IDENTIFIED BY '{pwd}';
        GRANT SELECT,INSERT,UPDATE ON bridgecheck.* TO 'writer'@'127.0.0.1';
    """
        ),
        encoding="utf-8",
    )
    load(fixture)
    (work / "writerpw").write_text(pwd)
    for key in ("owner", "other"):
        (work / key).write_text(secrets.token_hex(24))


@contextmanager
def database(args, work):
    if os.name == "nt":
        # Reuse sessioncheck's fresh server and its SELECT/INSERT/UPDATE-only account.
        sys.path.insert(0, str(HERE.parent))
        from sessioncheck.check import mysql

        processor = secrets.token_hex(24)
        with mysql(args.mysql_home, work, processor) as (port, _, sql):
            (work / "port").write_text(str(port))
            fixture(work, lambda path: sql(path.read_text(encoding="utf-8")), processor)
            yield
    else:
        with shared["instance"](args, work) as load:
            fixture(work, load)
            yield


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions to run this fixture")
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("jdk-home", "mysql-home", "maven-repo"):
        parser.add_argument(
            "--" + name,
            type=lambda arg: Path(arg).resolve(),
            required=True,
            **({"action": "append"} if name == "maven-repo" else {}),
        )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="write-") as tmp:
        work = Path(tmp)
        probe = compile_probe(args, work)
        with database(args, work):
            env = {
                "PATH": os.environ["PATH"],
                "HOME": str(work),
                "TMPDIR": str(work),
                "PYTHONPATH": str(PROJECT / "src"),
                "PYTHONUTF8": "1",
            }
            if os.name == "nt":
                env.update(SYSTEMROOT=os.environ["SYSTEMROOT"], TMP=str(work), TEMP=str(work))
                probe[1:1] = ["-Dwriteprobe.user=processor", "-Dfile.encoding=UTF-8"]
            server = subprocess.Popen(probe, cwd=work, stdin=subprocess.PIPE, env=env)
            try:
                for _ in range(400):
                    if server.poll() is not None:
                        raise RuntimeError("Java fixture stopped")
                    if (work / "http").exists() and (work / "http").stat().st_size:
                        break
                    time.sleep(0.1)
                else:
                    raise TimeoutError("Java fixture startup")
                subprocess.run(
                    [sys.executable, "-B", HERE / "verify.py", args.mysql_home / "bin/mysql"],
                    cwd=work,
                    env=env,
                    check=True,
                    timeout=90,
                )
            finally:
                server.stdin.close()
                try:
                    server.wait(10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


if __name__ == "__main__":
    main()
