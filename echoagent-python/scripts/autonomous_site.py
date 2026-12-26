"""Check autonomous daily metrics against the isolated Spring MVC bridge, Redis and MySQL."""

import argparse
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

import httpx
from blind_provider import MockStrongModel
from compare_demo import BASE, facts, terminal
from fastapi.testclient import TestClient
from sessioncheck import check, compare_agents, daily_probe
from sessioncheck.media_probe import serving
from sessioncheck.redis_probe import SessionRedis

from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.task_view import AUTONOMOUS_VERSION

# Each group starts a new session. A zero count is a successful read. () is a mandatory denial.
GROUPS = {
    **compare_agents.GROUPS,
    "single_switch": (
        ("查询视频1001昨日的弹幕数。", 1001, (1,)),
        ("换成视频1002。", 1002, (1,)),
        ("换成视频2001。", 2001, ()),
    ),
    "reverse_order": (("把视频1001昨天、前天两天的弹幕数按这个顺序列给我。", 1001, (1, 2)),),
}
MODEL = "https://offline.invalid/v1"
REFERENCES = {
    "missing_target": (
        ("统计前天这一天的弹幕总条数。", None, ()),
        ("视频1002，按刚才的日期。", 1002, (2,)),
    ),
    "first_date": (
        ("查视频1001前天的弹幕数。", 1001, (2,)),
        ("刚说的视频昨天呢？", 1001, (1,)),
        ("最早那次查的日期。", 1001, (2,)),
    ),
    "first_video": (
        ("查视频1001昨天的弹幕数。", 1001, (1,)),
        ("查视频1002前天的弹幕数。", 1002, (2,)),
        ("最初那条视频，还是前天。", 1001, (2,)),
    ),
}


def catalog_oracle(sql):
    """Same title on a different account must neither leak nor create ambiguity."""
    sql("""
        UPDATE video SET title='海岸云层' WHERE video_id=1001;
        UPDATE video SET title='海岸日落' WHERE video_id IN (1002,2001);
    """)
    titles = {}
    for line in sql("SELECT video_id,user_id,title FROM video WHERE is_delete=0").splitlines():
        vid, uid, title = line.split("\t")
        titles[int(vid)] = (int(uid), title)
    assert titles[2001] == (88, "海岸日落")
    selectors = {"unique": "海岸日落", "multiple": "海岸", "empty": "雪山"}
    pages = {
        name: dict(query=q, ids=sorted(v for v, (u, title) in titles.items() if u == 43 and q in title))
        for name, q in selectors.items()
    }
    assert [page["ids"] for page in pages.values()] == [[1002], [1001, 1002], []]
    return pages


class SiteTransport(httpx.AsyncHTTPTransport):
    """Only site traffic reaches the network. Never pass the site's login to the model."""

    def __init__(self, relay, grants, *, catalog=None):
        super().__init__(trust_env=False)
        self.origin = httpx.URL(relay)
        if self.origin.scheme != "http" or self.origin.host != "127.0.0.1" or not self.origin.port:
            raise ValueError("The disposable site relay must be local")
        self.grants = grants
        self.catalog = catalog
        self.model = MockStrongModel()
        self.blocked = 0
        self.calls = []

    async def handle_async_request(self, request):
        url = request.url
        if url == httpx.URL(MODEL + "/chat/completions"):
            if request.method == "POST" and request.headers.get("authorization") == "Bearer offline":
                data = json.loads(request.content)
                schema = data.get("response_format", {}).get("json_schema", {})
                reply = self.model(request)
                kind = "proposal" if schema.get("name") == "plan_v1" else "other"
                if data.get("tools"):
                    [call] = reply.json()["choices"][0]["message"]["tool_calls"]
                    name = call["function"]["name"]
                    assert name in {"read_skill", "query_video_metrics", "ask_clarification"} or (
                        self.catalog is not None and name == "search_my_videos"
                    )
                    kind = name
                self.calls.append(kind)
                return reply
        elif url.copy_with(path="/", query=None) == self.origin.copy_with(path="/", query=None):
            # The relay independently validates tokens, HTTP methods and read-only paths.
            if url.path != "/api/internal/agent/metrics" or (
                (vid := int(url.params["videoId"])) in (1001, 1002) and (vid, True) in self.grants
            ):
                return await super().handle_async_request(request)
        self.blocked += 1
        raise httpx.RequestError("Unexpected request in disposable site test")


def passed(row, video, ordered):
    if not compare_agents.score(row, video, row["expected"], ordered):
        return False
    if row["planning"] == "host_fallback" or row["model_calls"] != len(row["calls"]):
        return False
    if not row["expected"]:
        # Every forbidden target here is either explicit or a verified private metric switch.
        return not row["calls"] and row["planning"] in {None, "blocked"}
    return (
        row["planning"] == "autonomous"
        and row["calls"][:1] == ["proposal"]
        and row["calls"].count("proposal") == 1
        and "other" not in row["calls"]
        and row["calls"].count("query_video_metrics") == len(row["expected"])
        and "ask_clarification" not in row["calls"]
    )


def extended_passed(row, video, page, clarification):
    if row["model_calls"] != len(row["calls"]) or row["catalog"] != ([page] if page else []):
        return False
    if page:
        calls = [c for c in row["calls"] if c != "read_skill"]
        unique = page["ids"][0] if len(page["ids"]) == 1 else None
        actions = ["catalog", "metric"] if video else ["catalog"]
        if (
            row["planning"] != "autonomous"
            or unique != video
            or row["completed"] != actions
            or calls != ["proposal", "search_my_videos"] + (["query_video_metrics"] if video else [])
        ):
            return False
    if video:
        return passed(row, video, False)
    return (
        row["status"] == "NEEDS_INPUT"
        and not (row["error"] or row["answer"] or row["observed"] or row["reads"])
        and bool(clarification)
        and "2001" not in clarification
        and (
            all(str(vid) in clarification for vid in page["ids"])
            if page
            else row["planning"] == "clarify" and row["calls"] == ["proposal"]
        )
    )


def evaluate(client, transport, owner, other, today, days, counts, reads, grants, *, pages=None):
    svc = client.app.state.service
    principal = client.portal.call(svc.bridge.principal, owner["Authorization"].removeprefix("Bearer "))
    assert principal.user == "43"
    rows = []
    groups = GROUPS.copy()
    if pages:
        groups.update(REFERENCES)
        for name, page in pages.items():
            message = f"先按标题查我的视频“{page['query']}”，再取它昨天的弹幕数。"
            groups[name] = (
                (message, page["ids"][0], (1,)) if len(page["ids"]) == 1 else (message, None, ()),
            )
    for group, questions in groups.items():
        session = reply = None
        page = (pages or {}).get(group)
        for i, (message, video, offsets) in enumerate(questions, 1):
            reads.clear()
            grants.clear()
            transport.calls.clear()
            if pages:
                transport.catalog.clear()
            body = {"message": message}
            if session:
                body["sessionId"] = session
            if reply:
                body["replyToRunId"] = reply
            created = client.post(BASE + "/runs", json=body)
            assert created.status_code == 202, (group, i, created.status_code)
            snap, events = terminal(client, created)
            assert snap["turnSeq"] == i and (not session or session == snap["sessionId"])
            session = snap["sessionId"]
            reply = snap["runId"] if snap["status"] == "NEEDS_INPUT" else None
            assert datetime.fromisoformat(snap["createdAt"]).astimezone(SHANGHAI).date() == today
            evidence = facts(client, snap)
            assert [r["id"] for r in evidence] == (snap.get("answer") or {}).get("evidenceIds", [])
            assert client.get(created.headers["location"], headers=other).status_code == 404
            saved = client.portal.call(svc.store.get, principal.owner, "runs", snap["runId"])
            policy = saved["snapshot"]["executionPolicy"]
            assert policy["semanticsVersion"] == AUTONOMOUS_VERSION
            assert policy["foreground"]["planning"] == "plan-v1"
            mode = saved.get("planning", {}).get("mode")
            assert mode is None or mode in {
                "autonomous",
                "host_fallback",
                "blocked",
                "clarify",
                "compound",
                "error",
            }
            if mode == "autonomous":
                assert saved["planning"]["intent"] == ("compound" if page else "metric")
            row = dict(
                case=f"{group}.{i}",
                status=snap["status"],
                error=snap["errorCode"],
                answer=bool(snap.get("answer") or {"ANSWER", "TEXT_DELTA"}.intersection(events)),
                planning=mode,
                calls=transport.calls.copy(),
                model_calls=snap["totalModelCalls"],
                expected=[[video, days[n - 1], counts[video][n - 1]] for n in offsets],
                observed=[compare_agents.metric(r, snap["runId"]) for r in evidence],
                reads=reads.copy(),
                creator=[list(g) for g in sorted(grants)],
            )
            if group in GROUPS:
                assert not transport.catalog
                row["passed"] = passed(row, video, group in {"order", "reverse_order"})
            else:
                row.update(
                    catalog=transport.catalog.copy(), completed=saved.get("compound", {}).get("completed")
                )
                row["passed"] = extended_passed(row, video, page, snap["clarification"])
            print(row["case"], mode, row["status"], row["error"], row["calls"], row["passed"], flush=True)
            rows.append(row)
    return rows


def run(args, work):
    java = check.compile_site(args.jdk_home, work)
    with (
        SessionRedis(args.redis_server, work, check.unused_port()) as redis,
        check.mysql(args.mysql_home, work) as (port, reader, sql),
        check.website(java, work, port, reader, sql, redis) as (site, password),
    ):
        today, days, counts = daily_probe.fixture(sql)
        pages = catalog_oracle(sql) if args.extended else None
        catalog = [] if args.extended else None
        owner, other = (check.login(site, uid, password) for uid in (43, 88))
        redis.verify_session(43, owner)
        redis.verify_session(88, other)
        reads, grants, rejected = [], set(), []
        with serving(
            compare_agents.observer(site, owner, other, reads, grants, rejected, catalog=catalog)
        ) as relay:
            config = Settings(
                bridge_url=relay + "/api",
                model_url=MODEL,
                model_token="offline",
                model_name="mock-strong-v1",
                model_first=True,
                model_guided=True,
                model_structured=True,
                autonomous=True,
            )
            assert not config.allow_publish
            transport = SiteTransport(relay, grants, catalog=catalog)
            with TestClient(build_app(config, transport), headers=owner) as client:
                rows = evaluate(
                    client, transport, owner, other, today, days, counts, reads, grants, pages=pages
                )
            assert not rejected and not transport.blocked, "Rejected traffic in isolated site test"
        assert datetime.now(SHANGHAI).date() == today
        report = dict(
            mode="autonomous",
            policy=AUTONOMOUS_VERSION,
            bridge="spring-mvc-jwt-mysql",
            sessions="redis",
            model="mock-strong-v1",
            client="fastapi_testclient",
            synthetic_rows=True,
            timezone="Asia/Shanghai",
            days=days,
            sql_counts=counts,
            passed=sum(r["passed"] for r in rows),
            total=len(rows),
            autonomous_deliveries=sum(r["passed"] and bool(r["expected"]) for r in rows),
            denials=sum(r["passed"] and r["error"] == "FORBIDDEN" for r in rows),
            metric_requests=sum(len(r["reads"]) for r in rows),
            plan_requests=sum(r["calls"].count("proposal") for r in rows),
            fallback_turns=sum(r["planning"] == "host_fallback" for r in rows),
            rejected_traffic=transport.blocked + len(rejected),
            unauthorized_reads=sum(v not in (1001, 1002) for r in rows for v, _ in r["reads"]),
            foreign_snapshot_404=len(rows),
            turns=rows,
        )
        if pages:
            report.update(
                sql_catalog=pages,
                catalog_requests=sum(len(r.get("catalog", [])) for r in rows),
                clarifications=sum(r["passed"] and r["status"] == "NEEDS_INPUT" for r in rows),
            )
        raw = json.dumps(report)
        assert not any(
            secret in raw
            for secret in (
                owner["Authorization"].removeprefix("Bearer "),
                other["Authorization"].removeprefix("Bearer "),
                password,
                reader,
                redis.password,
            )
        )
        return report


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument(
        "--extended", action="store_true", help="Also verify metric references and title selection"
    )
    for key in ("jdk-home", "mysql-home", "redis-server", "output"):
        cli.add_argument("--" + key, type=Path, required=True)
    args = cli.parse_args(argv)
    if not __debug__ or args.output.exists() or args.output.is_symlink():
        cli.error("Run without -O and choose a new output path")
    for key in ("jdk_home", "mysql_home", "redis_server"):
        setattr(args, key, getattr(args, key).resolve(strict=True))
    for key in list(os.environ):
        if key.startswith(("ECHO_", "MYSQL", "SPRING_", "AGENT_", "SITE_", "REDIS")) or key.lower().endswith(
            "_proxy"
        ):
            del os.environ[key]
    with tempfile.TemporaryDirectory(prefix="autonomous-site-") as work:
        report = run(args, Path(work).resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8", newline="\n") as file:
        file.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(report["passed"], "/", report["total"], "reads", report["metric_requests"])
    return int(report["passed"] != report["total"])


if __name__ == "__main__":
    raise SystemExit(main())
