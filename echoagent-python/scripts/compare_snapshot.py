"""Cross-check actual Java and Python readers on one disposable, immutable SQL fixture.

Only the two daily aggregates are projected into the Java demo Agent schema.
Collection intervals, buckets and feedback use the website's real JDBC readers.
No command-line input can select an existing database, session or HTTP endpoint.
"""

import argparse
import asyncio
import json
import os
import secrets
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
from bridgecheck.check import compile_probe, instance
from check_rollout import interrupted
from compare_demo import AUTH, BASE, facts, metric_evidence, terminal
from compare_persistent import persistent_java
from fastapi.testclient import TestClient

from echoagent import windows
from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.feedback.snapshot import verify

HERE = Path(__file__).resolve().parent
AGENT = HERE.parents[1] / "EchoVideo/agent/src/main/java/com/tianmu/agent"
TODAY = date(2026, 1, 8)
SPELLINGS = [
    ("一月五号", "2026-01-05"),
    ("十二月三十一日", "2025-12-31"),
    ("1/3", "2026-01-03"),
    ("12-30", "2025-12-30"),
    ("这周二", "2026-01-06"),
    ("本周一", "2026-01-05"),
    ("本礼拜星期三", "2026-01-07"),
    ("1月3到6号", "2026-01-03,2026-01-06"),
    ("一月三日到六日", "2026-01-03,2026-01-06"),
    ("12月31到1月1", "2025-12-31,2026-01-01"),
    ("十二月三十一日到一月一日", "2025-12-31,2026-01-01"),
    ("12.31至1.3", "2025-12-31,2026-01-03"),
    ("12/30~1/1", "2025-12-30,2026-01-01"),
    ("12-30到01-02", "2025-12-30,2026-01-02"),
    ("一月三十二号", "REJECTED"),
    ("本周末", "REJECTED"),
    ("上个月底", "REJECTED"),
    ("前一阵子", "REJECTED"),
]


def python_days(phrase):
    message = windows.normalize(phrase, TODAY)
    try:
        span = windows.parse(message, datetime.combine(TODAY, datetime.min.time()))
        if span:
            return f"{span[0].date()},{span[1].date() - timedelta(days=1)}"
        return str(date.fromisoformat(message))
    except (AgentError, ValueError):
        return "REJECTED"


def calendar(jdk, work):
    subprocess.run(
        [
            jdk / "bin/javac",
            "-proc:none",
            "-encoding",
            "UTF-8",
            "-d",
            work,
            AGENT / "preparation/TaskTimeText.java",
            HERE / "fixtures/CalendarProbe.java",
        ],
        cwd=work,
        check=True,
    )
    payload = "".join(f"{text}\n" for text, _ in SPELLINGS)
    output = subprocess.check_output(
        [jdk / "bin/java", "-cp", work, "CalendarProbe", str(TODAY)],
        input=payload,
        encoding="utf-8",
        timeout=20,
        cwd=work,
    )
    results = []
    for (text, expected), java in zip(SPELLINGS, output.splitlines(), strict=True):
        py = python_days(text)
        assert py == expected, (text, py, expected)
        results.append(dict(text=text, expected=expected, java=java, python=py))
    return {"today": str(TODAY), "cases": results, "equal": sum(r["java"] == r["python"] for r in results)}


@contextmanager
def reader(probe, work):
    for name in ("owner", "other"):
        path = work / name
        path.write_text(secrets.token_hex(24))
        path.chmod(0o600)
    ready = work / "ready"
    process = subprocess.Popen([*probe, "with_likes", "serve"], cwd=work, stdin=subprocess.PIPE)
    try:
        for _ in range(600):
            if process.poll() is not None:
                raise RuntimeError("Java JDBC reader exited")
            if ready.exists() and ready.read_text().strip():
                yield f"http://127.0.0.1:{int(ready.read_text())}/api"
                return
            time.sleep(0.1)
        raise TimeoutError("Java JDBC reader startup")
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=10)


def project(work, load, reference, days):
    # Copy the website query results, never the expected answer, to the demo.
    received = {
        record["date"]: int(record["value"]) for record in reference if str(record["videoId"]) == "1001"
    }
    assert received == dict(zip(days, [4, 2], strict=True)), received
    fixture = work / "metric_fixture.sql"
    fixture.write_text(
        "".join(
            f"""REPLACE INTO dialogue_test.demo_video_metric
        (tenant_id, video_id, metric_date, metric_name, metric_value, metric_version,
         source, data_as_of, timezone_name, is_complete, is_demo)
        VALUES ('demo',1001,'{day}','bullet_count',{received[day]},'mysql-demo-v1',
                'mysql-demo-fixture',UTC_TIMESTAMP(6),'Asia/Shanghai',TRUE,TRUE);\n"""
            for day in days
        )
    )
    load(fixture)
    return received


def run(client, message, prior=None, *, reply=False):
    body = {"message": message}
    if prior:
        body["sessionId"] = prior["sessionId"]
        if reply and prior["status"] == "NEEDS_INPUT":
            body["replyToRunId"] = prior["runId"]
    response = client.post(BASE + "/runs", json=body)
    assert response.status_code == 202, (message, response.status_code)
    snap, _ = terminal(client, response)
    if prior:
        assert snap["sessionId"] == prior["sessionId"] and snap["turnSeq"] == prior["turnSeq"] + 1
    evidence = facts(client, snap)
    assert all(e["runId"] == snap["runId"] for e in evidence)
    return snap, evidence


def daily(java, py, days, values):
    one, two = days
    cases = [
        [("查询视频1001昨天的弹幕数", one), ("那前天呢？", two)],
        [(f"查询视频1001在{two}的弹幕数", two), ("重复上次的弹幕数", two)],
        [("昨天有多少条弹幕？", None), ("+视频1001", one), (f"那{two}呢？", two)],
        [("查询视频1001在2025-02-30的弹幕数", None), (f"+{two}", two), ("那昨天呢？", one)],
        [(f"查询视频1001在{date.fromisoformat(two):%m/%d}的弹幕数", two)],
        [(f"查询视频1001在{date.fromisoformat(one):%m-%d}的弹幕数", one)],
    ]
    rows = []
    for index, case in enumerate(cases, 1):
        recent = {"java": None, "python": None}
        for message, day in case:
            expected = (
                [("1001", day, "bullet_count", str(values[day]), "Asia/Shanghai", "True")] if day else []
            )
            row = dict(session=index, question=message.removeprefix("+"), expected=expected)
            for tag, c in (("java", java), ("python", py)):
                previous = recent[tag]
                snap, receipts = run(c, row["question"], previous, reply=message.startswith("+"))
                recent[tag] = snap
                metric = metric_evidence(receipts)
                ok = (
                    snap["status"] == ("SUCCEEDED" if day else "NEEDS_INPUT")
                    and metric == expected
                    and len(receipts) == len(expected)
                )
                if tag == "python":
                    assert ok, (message, snap["status"], metric)
                    if day:
                        assert receipts[0]["data"]["demo"] is False
                row[tag] = dict(status=snap["status"], metrics=metric, match=ok)
            rows.append(row)
    assert rows[0]["java"]["match"], "Java didn't read the projected SQL metric"
    return dict(
        questions=rows,
        java_matches=sum(r["java"]["match"] for r in rows),
        python_matches=sum(r["python"]["match"] for r in rows),
    )


async def chunks(path):
    with path.open("rb") as stream:
        while chunk := stream.read(4096):
            yield chunk


def collection(py, fixture, days, today):
    day = days[0]
    start = day + "T00:00:00"
    end = today.isoformat() + "T00:00:00"
    analysis = json.loads((fixture / "analysis.json").read_bytes())
    snap, receipts = run(py, f"统计视频1001从{day} 00:00到{today} 00:00的弹幕数")
    assert snap["status"] == "SUCCEEDED"
    current = receipts[0]["analysis"]
    assert current["query"] == {"videoId": 1001, "start": start, "end": end}
    for key in ("totalMessages", "uniqueSenders"):
        assert current[key] == int(analysis[key])
    expected = [(int(b["index"]), int(b["count"])) for b in analysis["buckets"]]
    assert expected == [(b["index"], b["count"]) for b in current["buckets"]]
    assert len(expected) == 12 and sum(n for _, n in expected) == 4
    results = {
        "overview": dict(
            query=current["query"],
            total=current["totalMessages"],
            senders=current["uniqueSenders"],
            buckets=[n for _, n in expected],
        ),
        "feedback": [],
    }
    # Correctly distinguish an authorized zero from an empty or denied receipt.
    zero = next(m for m in json.loads((fixture / "metrics.json").read_bytes()) if int(m["videoId"]) == 1004)
    snap, receipts = run(py, "查询视频1004昨天的弹幕数")
    assert snap["status"] == "SUCCEEDED" and len(receipts) == 1
    observed = receipts[0]["data"]
    for key in ("metric", "source", "metricVersion", "date", "timezone", "complete", "demo"):
        assert observed[key] == zero[key]
    assert observed["date"] == day and observed["value"] == int(zero["value"]) == 0
    results["zero"] = {k: observed[k] for k in ("videoId", "date", "metric", "value")}

    requests = json.loads((fixture / "requests.json").read_bytes())
    for name, qualifier in (("comments", "只看评论"), ("danmaku", "只看弹幕"), ("both", "评论和弹幕都看")):
        request = requests[name]
        units, receipt = asyncio.run(verify(chunks(fixture / f"{name}.ndjson"), request))
        snap, receipts = run(py, f"给视频1001生成昨天的观众反馈报告，{qualifier}")
        assert snap["status"] == "SUCCEEDED" and len(receipts) == 1, (name, snap["status"], snap["errorCode"])
        fact = receipts[0]["feedback"]
        scope = fact["request"]
        assert sorted(scope["sources"]) == sorted(request["sources"])
        assert scope["start"] == start and scope["end"] == end and scope["videoId"] == 1001
        assert fact["demo"] is False and fact["counts"] == receipt.counts.model_dump()
        assert (fact["counts"]["comments"], fact["counts"]["danmaku"]) == {
            "comments": (5, 0),
            "danmaku": (0, 4),
            "both": (5, 4),
        }[name]
        report = py.get(fact["jsonUrl"]).raise_for_status().json()
        assert sorted(r["id"] for r in report["originalSearchPool"]) == sorted(u.id for u in units)
        old, items = run(py, "查看上次报告", snap)
        assert old["status"] == "SUCCEEDED" and len(items) == 1
        page = items[0]["lookup"]["data"]
        assert page["source_run_id"] == snap["runId"] and page["source_evidence_id"] == receipts[0]["id"]
        assert page["request"] == scope and page["content"]["counts"] == fact["counts"]
        assert page["historical"] and page["freshness"] == "SOURCE_SNAPSHOT_ONLY"
        assert page["artifact_id"] == fact["artifactId"] and page["data_as_of"] == fact["dataAsOf"]
        assert page["data_cutoff_date"] == day
        results["feedback"].append(
            dict(
                sources=scope["sources"],
                counts=fact["counts"],
                rows=len(units),
                row_ids_matched=True,
                history_cutoff=page["data_cutoff_date"],
            )
        )
    return results


def compare(args, work):
    result = {"calendar": calendar(args.jdk_home, work)}
    if args.calendar_only:
        return result
    today = datetime.now(SHANGHAI).date()
    days = [str(today - timedelta(days=n)) for n in (1, 2)]
    probe = compile_probe(args, work)
    with instance(args, work) as load:
        load("schema.sql")
        load("likes.sql")
        with reader(probe, work) as base, persistent_java(args, work, load) as url:
            cfg = Settings(bridge_url=base, database=f"sqlite+aiosqlite:///{work}/agent.db")
            fixture = work / "with_likes"
            values = project(work, load, json.loads((fixture / "metrics.json").read_bytes()), days)
            auth = {"Authorization": "Bearer " + (work / "owner").read_text()}
            with (
                httpx.Client(base_url=url, headers=AUTH, trust_env=False, timeout=90) as java,
                TestClient(build_app(cfg), headers=auth) as py,
            ):
                result["daily"] = daily(java, py, days, values)
                result["website"] = collection(py, fixture, days, today)
    assert datetime.now(SHANGHAI).date() == today, "Rerun without crossing midnight"
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--jdk-home", type=Path, required=True)
    cli.add_argument("--calendar-only", action="store_true")
    for key in ("jar", "mysql-home", "maven-repo"):
        cli.add_argument("--" + key, type=Path)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    if not __debug__ or args.output.exists():
        cli.error("Run without -O and choose a new output path")
    if not args.calendar_only and not all((args.jar, args.mysql_home, args.maven_repo)):
        cli.error("Need --jar, --mysql-home, --maven-repo for the SQL checks")
    signal.signal(signal.SIGTERM, interrupted)
    args.java_home = args.jdk_home = args.jdk_home.resolve()
    if args.jar:
        args.jar = args.jar.resolve()
    for name in list(os.environ):
        if name.startswith(("ECHO_", "MYSQL", "SPRING_", "AGENT_")):
            del os.environ[name]
    with tempfile.TemporaryDirectory(prefix="snapshot-", dir="/tmp") as temp:
        result = compare(args, Path(temp))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print("Calendar", result["calendar"]["equal"], "/", len(SPELLINGS))
    if "daily" in result:
        data = result["daily"]
        print("Daily matches", data["java_matches"], data["python_matches"], "out of", len(data["questions"]))
        print("Website JDBC and Python agree on buckets and three source sets, including report rereads")


if __name__ == "__main__":
    main()
