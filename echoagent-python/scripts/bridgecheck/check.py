"""Compile the actual Java bridge and check its output with a disposable MySQL instance."""

import argparse
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
SITE = PROJECT.parent / "EchoVideo/src/main/java/com/orangecode/tianmu"
SOURCES = (
    "AgentBridgeController",
    "BusinessReadDatabase",
    "BusinessDanmakuAnalysis",
    "BusinessFeedbackSnapshot",
    "BridgeException",
    "BridgeProperties",
    "BusinessMetrics",
)
DEPENDENCIES = {
    "3.5.4": "spring-boot spring-boot-autoconfigure",
    "6.2.9": "spring-core spring-beans spring-context spring-aop spring-expression spring-jcl spring-jdbc spring-tx spring-web",
    "2.19.2": "jackson-annotations jackson-core jackson-databind jackson-datatype-jdk8 jackson-datatype-jsr310 jackson-module-parameter-names",
    "1.15.2": "micrometer-commons micrometer-observation",
    "6.3.1": "HikariCP",
    "9.3.0": "mysql-connector-j",
    "2.0.17": "slf4j-api",
}


def compile_probe(args, work):
    wanted = {f"{name}-{version}.jar" for version, names in DEPENDENCIES.items() for name in names.split()}
    jars = [jar.resolve() for jar in args.maven_repo.rglob("*.jar") if jar.name in wanted]
    if len(jars) != len(wanted) or wanted != {jar.name for jar in jars}:
        raise ValueError(f"Missing or duplicate Maven dependencies: {wanted - {jar.name for jar in jars}}")
    cp = os.pathsep.join(map(str, jars))
    src = [SITE / "agentbridge" / (name + ".java") for name in SOURCES]
    classes = work / "classes"
    classes.mkdir()
    subprocess.run(
        [
            args.jdk_home / "bin/javac",
            "-encoding",
            "UTF-8",
            "-proc:none",
            "-d",
            classes,
            "-cp",
            cp,
            *src,
            SITE / "config/JsonConfig.java",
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
        "Probe",
    ]


@contextmanager
def instance(args, work):
    # No shared defaults, existing database, credentials or server endpoint.
    home = args.mysql_home.resolve()
    sock = work / "sql.sock"
    data = work / "db"
    data.mkdir()
    server = [
        home / "bin/mysqld",
        "--no-defaults",
        f"--basedir={home}",
        f"--datadir={data}",
        f"--socket={sock}",
        f"--pid-file={work}/sql.pid",
        "--mysqlx=0",
        "--skip-log-bin",
        "--skip-name-resolve",
        "--default-time-zone=+00:00",
    ]
    client = [
        home / "bin/mysql",
        "--no-defaults",
        "--no-login-paths",
        "--protocol=SOCKET",
        f"--socket={sock}",
        "-uroot",
        "--default-character-set=utf8mb4",
    ]
    clean = {k: v for k, v in os.environ.items() if not k.startswith("MYSQL")}
    subprocess.run([*server, "--initialize-insecure", "--skip-networking"], cwd=work, check=True, env=clean)

    @contextmanager
    def running(flags):
        process = subprocess.Popen([*server, *flags], cwd=work, env=clean)
        try:
            for _ in range(300):
                if process.poll() is not None:
                    raise RuntimeError("Temporary MySQL exited before accepting a connection")
                if sock.exists():
                    with socket.socket(socket.AF_UNIX) as probe:
                        if probe.connect_ex(str(sock)) == 0:
                            break
                time.sleep(0.1)
            else:
                raise TimeoutError("Temporary MySQL startup")
            yield
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait()

    rootpw = secrets.token_hex(24)
    readpw = secrets.token_hex(24)
    (work / "readpw").write_text(readpw)
    with running(["--skip-networking"]):
        sql = f"""ALTER USER 'root'@'localhost' IDENTIFIED BY '{rootpw}';
        CREATE DATABASE bridgecheck DEFAULT CHARACTER SET utf8mb4;
        CREATE USER 'reader'@'127.0.0.1' IDENTIFIED BY '{readpw}';
        GRANT SELECT ON bridgecheck.* TO 'reader'@'127.0.0.1';
        """
        subprocess.run(client, check=True, input=sql.encode(), cwd=work, env=clean)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    (work / "port").write_text(str(port))
    cfg = work / "private.cnf"
    cfg.write_text(f"[client]\npassword={rootpw}\n")
    cfg.chmod(0o600)
    client[1] = f"--defaults-file={cfg}"

    def load(filename):
        subprocess.run(
            [*client, "bridgecheck"], check=True, input=(HERE / filename).read_bytes(), cwd=work, env=clean
        )

    with running(["--bind-address=127.0.0.1", f"--port={port}"]):
        yield load


def probe_api(probe, variant, work, mysql_home, env):
    for name in ("owner", "other"):
        key = work / name
        key.write_text(secrets.token_hex(24))
        key.chmod(0o600)
    ready = work / "ready"
    ready.unlink(missing_ok=True)
    process = subprocess.Popen([*probe, variant, "serve"], cwd=work, env=env, stdin=subprocess.PIPE)
    try:
        for _ in range(600):
            if process.poll() is not None:
                raise RuntimeError("Java probe exited before becoming ready")
            if ready.exists() and ready.read_text().strip():
                break
            time.sleep(0.1)
        else:
            raise TimeoutError("Java bridge startup")
        subprocess.run(
            [sys.executable, HERE / "verify_api.py", mysql_home, variant],
            cwd=work,
            env=env,
            check=True,
            timeout=90,
        )
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("jdk-home", "mysql-home", "maven-repo"):
        parser.add_argument("--" + name, required=True, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bridgecheck-") as tmp:
        work = Path(tmp)
        probe = compile_probe(args, work)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ECHO_", "MYSQL", "PYTHONOPTIMIZE"))}
        env["PYTHONPATH"] = str(PROJECT / "src")
        with instance(args, work) as load:
            for schema, name in [("schema.sql", "without_likes"), ("likes.sql", "with_likes")]:
                load(schema)
                for suffix in ("", "_numeric"):
                    if name == "with_likes":
                        probe_api(probe, name + suffix, work, args.mysql_home, env)
                    else:
                        subprocess.run([*probe, name + suffix], cwd=work, env=env, check=True, timeout=60)
        subprocess.run([sys.executable, HERE / "verify.py"], env=env, cwd=work, check=True)


if __name__ == "__main__":
    main()
