"""Start the original Vue preview or the local development stack. Standard library only."""

import argparse
import base64
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "EchoVideo"
FRONT = SITE / "front"
AGENT = ROOT / "echoagent-python"
WIN = os.name == "nt"
PYTHON = AGENT / ".venv" / ("Scripts/python.exe" if WIN else "bin/python")
BACKEND = SITE / "target/tianmu-0.0.1-SNAPSHOT.jar"
LEGACY = SITE / "agent/target/operations-agent-0.7.0-SNAPSHOT.jar"
HOST = "127.0.0.1"
API = "http://127.0.0.1:8101/api"
ENV = os.environ
CLEAN = {
    k: v
    for k, v in ENV.items()
    if not k.upper().startswith(
        (
            "ECHO_",
            "TIANMU_",
            "JWT_",
            "BUSINESS_",
            "DEEPSEEK_",
            "AGENT_",
            "VUE_APP_",
            "SPRING_",
            "SERVER_",
            "FEEDBACK_",
            "VIDEO_",
            "NODE_ENV",
        )
    )
}
JDK = Path(ENV["JAVA_HOME"]) / "bin" if ENV.get("JAVA_HOME") else None
JAVA = str(JDK / ("java.exe" if WIN else "java")) if JDK else "java"
NPM = shutil.which("npm")
children = []


def check(args):
    dev = args.mode == "dev"
    errors = []
    ports = {"dev": [8080, 8101, 9101, 8201], "preview": [4173], "assistant": [8210]}
    for port in ports[args.mode]:
        try:
            with socket.socket() as s:
                s.bind((HOST, port))
        except OSError:
            errors.append(f"端口 {port} 不可用")
    if not NPM or not shutil.which("node"):
        errors.append("请安装 Node.js 和 npm")
    else:
        version = subprocess.check_output(["node", "--version"], text=True, env=CLEAN)
        major, minor = map(int, version.strip().lstrip("v").split(".")[:2])
        if not (major == 20 and minor >= 19 or (major, minor) >= (22, 13)):
            errors.append("推荐 Node.js 22.13+ 或 24 LTS")
    files = [FRONT / "package-lock.json"]
    if args.skip_build:
        files.append(
            FRONT
            / {
                "preview": "dist-pages/index.html",
                "assistant": "dist/index.html",
                "dev": "node_modules/@vue/cli-service/package.json",
            }[args.mode]
        )
    if args.mode == "assistant":
        if sys.version_info < (3, 11):
            errors.append("Python Agent 需要 Python 3.11+")
        files.append(PYTHON if args.skip_build else AGENT / "requirements.lock")
    if dev:
        required = [
            "TIANMU_DB_PASSWORD",
            "TIANMU_MINIO_ACCESS_KEY",
            "TIANMU_MINIO_SECRET_KEY",
            "JWT_SECRET_BASE64",
            "BUSINESS_ACTIVE_USER_STATES",
        ]
        if args.agent == "java":
            required.extend(["AGENT_JDBC_URL", "AGENT_DB_USER", "AGENT_DB_PASSWORD", "DEEPSEEK_API_KEY"])
            if ENV.get("AGENT_JDBC_URL"):

                def schema(url):
                    return url.partition("?")[0].rsplit("/", 1)[-1].casefold()

                db = schema(ENV["AGENT_JDBC_URL"])
                if not db or db == schema(ENV.get("TIANMU_JDBC_URL", "tianmu")):
                    errors.append("Java Agent 需使用独立 MySQL 库")
        else:
            if sys.version_info < (3, 11):  # noqa: UP036 - launcher can run before venv setup
                errors.append("Python Agent 需要 Python 3.11+")
            if any(ENV.get("ECHO_MODEL_" + k) for k in ("NAME", "TOKEN", "URL")):
                required.extend(["ECHO_MODEL_URL", "ECHO_MODEL_NAME", "ECHO_MODEL_TOKEN"])
                if ENV.get("ECHO_MODEL_CATALOG"):
                    errors.append("单模型和 ECHO_MODEL_CATALOG 只能选一项")
            files.append(PYTHON if args.skip_build else AGENT / "requirements.lock")
        missing = [k for k in required if not ENV.get(k, "").strip()]
        if missing:
            errors.append("缺少环境变量 " + ", ".join(missing))
        if ENV.get("JWT_SECRET_BASE64"):
            try:
                if len(base64.b64decode(ENV["JWT_SECRET_BASE64"], validate=True)) < 32:
                    raise ValueError
            except ValueError:
                errors.append("JWT_SECRET_BASE64 需为至少 32 字节密钥的 Base64")
        if not shutil.which(JAVA) or not re.search(
            r'version "17[."]',
            subprocess.run([JAVA, "-version"], env=CLEAN, check=False, capture_output=True, text=True).stderr,
        ):
            errors.append("请将 JAVA_HOME 指向 JDK 17")
        if args.skip_build:
            files.append(BACKEND)
            if args.agent == "java":
                files.append(LEGACY)
        else:
            files.append(SITE / ("mvnw.cmd" if WIN else "mvnw"))
    errors.extend(f"缺少 {p.relative_to(ROOT)}" for p in files if not p.is_file())
    if errors:
        raise RuntimeError("\n".join(errors))


def supervise():
    for name, p in children:
        if p.poll() is not None:
            raise RuntimeError(f"{name} 已退出，返回码 {p.returncode}，请查看上方日志")
    time.sleep(0.3)


def start(name, cwd, cmd, env=CLEAN, ports=()):
    print(f"启动 {name} ...", flush=True)
    options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WIN else {"start_new_session": True}
    p = subprocess.Popen(cmd, cwd=cwd, env=env, **options)
    children.append((name, p))
    if not ports:
        if p.wait():
            raise RuntimeError(f"{name} 失败")
        children.pop()
        return
    deadline = time.monotonic() + 180
    for port in ports:
        while time.monotonic() < deadline:
            supervise()
            try:
                with socket.create_connection((HOST, port), timeout=0.5):
                    break
            except OSError:
                pass
        else:
            raise RuntimeError(f"{name} 等待端口 {port} 超时")


def stop():
    for _, p in reversed(children):
        if WIN:
            if p.poll() is None:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], check=False, capture_output=True)
        else:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    for _, p in children:
        try:
            p.wait(timeout=6)
        except subprocess.TimeoutExpired:
            if WIN:
                p.kill()
            else:
                os.killpg(p.pid, signal.SIGKILL)
            p.wait()


def install_python():
    if not PYTHON.is_file():
        start("创建虚拟环境", AGENT, [sys.executable, "-m", "venv", ".venv"])
    start("安装 Agent 依赖", AGENT, [PYTHON, "-m", "pip", "install", "-r", "requirements.lock"])


def run(args):
    dev = args.mode == "dev"
    if not args.skip_build:
        start("npm ci", FRONT, [NPM, "ci", "--include=dev", "--no-audit", "--no-fund"])
    if args.mode == "assistant":
        if not args.skip_build:
            build_env = dict(
                CLEAN, NODE_ENV="production", VUE_APP_PAGES="false", VUE_APP_AGENT_MEMORY_ENABLED="true"
            )
            start("构建 Vue 助手", FRONT, [NPM, "run", "build"], build_env)
            install_python()
        env = dict(CLEAN, PYTHONPATH=str(AGENT / "src"))
        command = [PYTHON, "-m", "echoagent.webdemo", FRONT / "dist"]
        if args.require_visual:
            command.append("--require-visual")
        if args.local_port is not None:
            command.extend(["--local-port", str(args.local_port), "--model", args.model])
            if args.structured:
                command.append("--structured")
            print(f"本地模型 {args.model}，消息和演示材料将送到 127.0.0.1:{args.local_port}。")
        start("Vue + Python 本地演示", AGENT, command, env, [8210])
        return "http://127.0.0.1:8210/agent"
    if not dev:
        pages = dict(
            CLEAN,
            PORT="4173",
            NODE_ENV="production",
            VUE_APP_PAGES="true",
            VUE_APP_AGENT_MEMORY_ENABLED="false",
        )
        if not args.skip_build:
            start("构建 Pages", FRONT, [NPM, "run", "build:pages"], pages)
        start("静态预览", FRONT, [NPM, "run", "preview:pages"], pages, [4173])
        return "http://127.0.0.1:4173/EchoVideo/"

    legacy = args.agent == "java"
    if not args.skip_build:
        mvn = [str(SITE / "mvnw.cmd")] if WIN else ["sh", "mvnw"]
        package = [*mvn, "-B", "-Dmaven.test.skip=true", "package"]
        start("构建网站", SITE, package)
        if legacy:
            start("构建原版 Agent", SITE, [*package, "-f", "agent/pom.xml"])
        else:
            install_python()
    business = dict(CLEAN, **{k: v for k, v in ENV.items() if k.startswith(("TIANMU_", "BUSINESS_", "JWT_"))})
    business.update(
        TIANMU_SERVER_ADDRESS=HOST,
        TIANMU_SERVER_PORT="8101",
        TIANMU_NETTY_PORT="9101",
        AGENT_BRIDGE_ENABLED="true",
    )
    start("Java 网站和业务桥", SITE, [JAVA, "-jar", BACKEND], business, [8101, 9101])
    if legacy:
        env = dict(
            CLEAN,
            **{
                k: v
                for k, v in ENV.items()
                if k.startswith(("AGENT_", "DEEPSEEK_", "TIANMU_MINIO_", "FEEDBACK_", "VIDEO_"))
            },
        )
        env.setdefault("AGENT_OBJECT_STORE", "file")
        env["BUSINESS_BASE_URL"] = API
        start(
            "Java Agent",
            SITE / "agent",
            [
                JAVA,
                "-jar",
                LEGACY,
                "--spring.profiles.active=business,deepseek,persistent",
                "--server.address=" + HOST,
                "--server.port=8201",
            ],
            env,
            [8201],
        )
    else:
        env = dict(CLEAN, **{k: v for k, v in ENV.items() if k.startswith("ECHO_")})
        env.update(
            ECHO_MODE="business",
            ECHO_BRIDGE_URL=API,
            ECHO_DATABASE="sqlite+aiosqlite:///./site-local.db",
            ECHO_ALLOW_PUBLISH="0",
        )
        start(
            "Python Agent",
            AGENT,
            [
                PYTHON,
                "-m",
                "uvicorn",
                "echoagent.app:app",
                "--app-dir",
                "src",
                "--host",
                HOST,
                "--port",
                "8201",
                "--workers",
                "1",
            ],
            env,
            [8201],
        )
    vue = dict(
        CLEAN,
        NODE_ENV="development",
        VUE_APP_PAGES="false",
        VUE_APP_AGENT_MEMORY_ENABLED="true",
        TIANMU_API_PROXY_TARGET="http://127.0.0.1:8101",
        TIANMU_AGENT_PROXY_TARGET="http://127.0.0.1:8201",
        VUE_APP_DANMU_WS_BASE_URL="ws://127.0.0.1:9101/ws/bulletScreen/",
    )
    start("Vue", FRONT, [NPM, "run", "serve", "--", "--host", HOST, "--port", "8080"], vue, [8080])
    return "http://127.0.0.1:8080/"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["preview", "assistant", "dev"])
    parser.add_argument("--agent", choices=["python", "java"])
    parser.add_argument("--skip-build", action="store_true", help="Reuse installed dependencies and builds")
    parser.add_argument("--check", action="store_true", help="Local preflight only")
    parser.add_argument(
        "--require-visual",
        action="store_true",
        help="Ask before generating a feedback-only report in assistant",
    )
    parser.add_argument("--local-port", type=int, help="assistant 模式使用的本机模型服务端口")
    parser.add_argument("--model", help="本机模型服务中已加载的模型名称")
    parser.add_argument(
        "--structured", action="store_true", help="对支持 JSON Schema 的本机模型启用分类和报告结构约束"
    )
    args = parser.parse_args()
    if args.local_port is not None or args.model is not None or args.structured:
        if args.mode != "assistant":
            parser.error("本机模型选项仅适用于 assistant")
        sys.path.insert(0, str(AGENT / "src"))
        from echoagent.local_provider import demo_options

        try:
            demo_options(args.local_port, args.model, args.structured, 8210)
        except ValueError as exc:
            parser.error(str(exc))
        finally:
            sys.path.pop(0)
    if args.mode != "assistant" and args.require_visual:
        parser.error("--require-visual 仅适用于 assistant")
    if args.mode != "dev" and args.agent:
        parser.error("--agent 仅适用于 dev")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        check(args)
        if args.check:
            print("本地检查通过，未连接中间件或验证账号。")
            return 0
        url = run(args)
        print(f"端口已就绪，访问 {url}  按 Ctrl+C 退出。", flush=True)
        while True:
            supervise()
    except KeyboardInterrupt:
        return 130
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        stop()


if __name__ == "__main__":
    sys.exit(main())
