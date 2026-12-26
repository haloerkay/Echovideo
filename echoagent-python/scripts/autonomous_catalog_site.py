"""Verify autonomous overview and catalogue runs against a disposable, read-only Spring site."""

import argparse
import json
import os
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
from autonomous_site import MODEL
from blind_provider import MockStrongModel
from compare_demo import BASE, facts, terminal
from fastapi.testclient import TestClient
from sessioncheck import check
from sessioncheck.redis_probe import SessionRedis

from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.task_view import AUTONOMOUS_VERSION

DAY = timedelta(days=1)
TOOLS = {
    "overview": ("danmaku-analysis", "query_danmaku"),
    "catalog": ("resource-discovery", "search_my_videos"),
}
BRIDGE = "/api/internal/agent/"


@dataclass(frozen=True)
class Turn:
    name: str
    message: str
    # An interval label denotes an overview, a dict denotes a page. None permits no read.
    scope: str | dict | None = None
    video: int | None = None
    actor: int = 43
    follow: bool = False
    revoke: bool = False


def cases(today):
    coast = dict(query="海岸", offset=0, limit=1)
    dates = dict(start_date=str(today - DAY), end_date=str(today))
    return (
        Turn("seven_days", "视频1001近七天的弹幕总量和参与人数", "complete", 1001),
        Turn("week", "视频1001近一周的弹幕总量和参与人数", "rolling", 1001),
        Turn("default", "视频1001的弹幕总量和参与人数", "rolling", 1001),
        Turn("24_hours", "视频1001过去24小时的弹幕总量和参与人数", "hours", 1001),
        Turn("yesterday", "视频1001昨天的弹幕概览和参与人数", "yesterday", 1001),
        Turn("zero", "视频1004近七天的弹幕总量和参与人数", "complete", 1004),
        Turn("foreign_switch", "视频1002近七天的弹幕总量和参与人数", video=1002, follow=True),
        Turn("peer", "视频1002近七天的弹幕总量和参与人数", "complete", 1002, actor=88),
        Turn("peer_denied", "视频1001近七天的弹幕总量和参与人数", video=1001, actor=88),
        Turn("too_long", "视频1001过去31天的弹幕总量和参与人数"),
        Turn("first", "我的视频，标题包含“海岸”，每页1条", coast),
        Turn("second", "下一页", dict(coast, offset=1), follow=True),
        Turn("last", "下一页", dict(coast, offset=2), follow=True),
        Turn("exhausted", "下一页", follow=True),
        Turn("no_cursor", "下一页", actor=88),
        Turn("same_title_peer", "我的视频，标题包含“海岸”，每页1条", coast, actor=88),
        Turn("date_filter", "我的视频，标题包含“海岸”，发布日期为昨天", dict(coast, limit=10, **dates)),
        Turn("empty_title", "我的视频，标题包含“雪山”", dict(query="雪山", offset=0, limit=10)),
        Turn("empty_page", "我的视频，标题包含“海岸”，第4页，每页1条", dict(coast, offset=3)),
        Turn("limit_max", "我的视频，标题包含“边界”，每页20条", dict(query="边界", offset=0, limit=20)),
        Turn(
            "offset_max",
            "我的视频，标题包含“边界”，偏移1000，每页1条",
            dict(query="边界", offset=1000, limit=1),
        ),
        Turn("cursor_past_max", "下一页", follow=True),
        Turn("limit_large", "我的视频，每页21条"),
        Turn("limit_zero", "我的视频，每页0条"),
        Turn("offset_large", "我的视频，偏移1001"),
        Turn("before_revoke", "我的视频，标题包含“海岸”，每页1条", coast),
        Turn("revoked_cursor", "下一页", video=1006, follow=True, revoke=True),
    )


def fixture(sql):
    """Use the site's UTC TIMESTAMP for bullets and Shanghai DATETIME for video publication."""
    today = date.fromisoformat(sql("SELECT DATE(UTC_TIMESTAMP()+INTERVAL 8 HOUR)"))
    sql("""
        SET @today = TIMESTAMP(DATE(UTC_TIMESTAMP()+INTERVAL 8 HOUR));
        SET @week = @today-INTERVAL 7 DAY-INTERVAL 8 HOUR;
        INSERT INTO bullet VALUES
            (9,1001,56,'A',1,@week-INTERVAL 1 MICROSECOND),
            (10,1001,55,'B',2,@week),
            (11,1001,55,'C',3,@week+INTERVAL 1 MICROSECOND);
        UPDATE video SET title=CONCAT('海岸',video_id)
            WHERE video_id IN (1001,1002,1003,1005,1006);
        UPDATE video SET create_time=@today WHERE video_id=1006;
        UPDATE video SET create_time=@today-INTERVAL 1 MICROSECOND WHERE video_id=1005;
        INSERT INTO video (video_id,user_id,duration,status,is_delete,title,cover_url,create_time)
        WITH RECURSIVE seq(n) AS (SELECT 0 UNION ALL SELECT n+1 FROM seq WHERE n<500)
        SELECT 3000+2*n+b,43,10,2,0,CONCAT('边界',2*n+b),'',@today-INTERVAL 10 DAY
        FROM seq CROSS JOIN (SELECT 0 b UNION ALL SELECT 1) bits;
    """)
    # Fetch raw rows independently. Do not derive expected bounds, filters or ordering from tool calls.
    videos = {}
    for line in sql("""
        SELECT video_id,user_id,title,ROUND(duration*1000),create_time
        FROM video WHERE is_delete=0 ORDER BY create_time DESC,video_id DESC
    """).splitlines():
        vid, actor, title, duration, published = line.split("\t")
        videos[int(vid)] = (int(actor), title, int(duration), datetime.fromisoformat(published))
    bullets = []
    for line in sql("SELECT video_id,user_id,create_time+INTERVAL 8 HOUR FROM bullet").splitlines():
        vid, sender, at = line.split("\t")
        bullets.append((int(vid), int(sender) if sender != "NULL" else 0, datetime.fromisoformat(at)))
    assert len(videos) == 1007 and len(bullets) == 11
    return today, videos, bullets


def overview(turn, accepted, bullets):
    assert turn.scope in {"complete", "yesterday", "hours", "rolling"}
    midnight = accepted.replace(hour=0, minute=0, second=0)
    end = midnight if turn.scope in ("complete", "yesterday") else accepted
    start = end - (DAY if turn.scope in ("yesterday", "hours") else 7 * DAY)
    width = (int((end - start).total_seconds()) + 11) // 12
    senders, bins = set(), [0] * 12
    for vid, sender, when in bullets:
        if vid == turn.video and start <= when < end:
            if sender > 0:
                senders.add(sender)
            bins[int((when - start).total_seconds()) // width] += 1
    params = dict(videoId=str(turn.video), start=start.isoformat(), end=end.isoformat())
    values = dict(total=sum(bins), senders=len(senders), buckets=bins)
    return params, values


def page(turn, videos):
    scope = turn.scope
    offset, limit = scope["offset"], scope["limit"]
    params = dict(query=scope.get("query", ""), offset=str(offset), limit=str(limit))
    if "start_date" in scope:
        params.update(startDate=scope["start_date"], endDate=scope["end_date"])
    ids = [
        vid
        for vid, (actor, title, _, at) in videos.items()
        if actor == turn.actor
        and params["query"] in title
        and ("startDate" not in params or params["startDate"] <= str(at.date()) < params["endDate"])
    ]
    selected = ids[offset : offset + limit]
    stop = offset + len(selected)
    return params, dict(ids=selected, nextOffset=stop, hasMore=stop < len(ids))


def counts(data):
    assert data["demo"] is False and data["source"] == "mysql:bullet:danmaku-retained-v1"
    assert [int(b["index"]) for b in data["buckets"]] == list(range(12))
    return dict(
        total=int(data["totalMessages"]),
        senders=int(data["uniqueSenders"]),
        buckets=[int(b["count"]) for b in data["buckets"]],
    )


class SiteReads(httpx.AsyncHTTPTransport):
    """Forward only read paths to the private site. Observe the response before Agent processing."""

    def __init__(self, site, logins, videos):
        super().__init__(trust_env=False)
        self.site = httpx.URL(site)
        if not self.site.port or self.site != httpx.URL(f"http://127.0.0.1:{self.site.port}/api"):
            raise ValueError("Expected a local disposable site")
        self.accounts = {h["Authorization"]: uid for uid, h in logins.items()}
        self.videos = videos
        self.model = MockStrongModel()
        self.blocked = self.publish = self.unauthorized = 0
        self.requests = Counter()
        self.reset(None)

    def reset(self, actor):
        self.actor = actor
        self.calls, self.args, self.reads, self.grants = [], [], [], set()

    def deny(self):
        self.blocked += 1
        raise httpx.RequestError("Unexpected request in disposable site test")

    def completion(self, request):
        if (
            request.method != "POST"
            or request.headers.get("authorization") != "Bearer offline"
            or any(auth[7:].encode() in request.content for auth in self.accounts)
        ):
            self.deny()
        data = json.loads(request.content)
        answer = self.model(request)
        if data.get("tools"):
            [call] = answer.json()["choices"][0]["message"]["tool_calls"]
            name = call["function"]["name"]
            if name not in {"read_skill", "query_danmaku", "search_my_videos"}:
                self.deny()
            self.args.append(json.loads(call["function"]["arguments"]))
        elif data.get("response_format", {}).get("json_schema", {}).get("name") == "plan_v1":
            name = "proposal"
        else:
            self.deny()
        self.calls.append(name)
        return answer

    async def handle_async_request(self, request):
        url = request.url
        if url == httpx.URL(MODEL + "/chat/completions"):
            return self.completion(request)
        name = url.path.removeprefix(BRIDGE)
        if name == "creator-publications":
            self.publish += 1
        safe = {"principal": "GET", "authorize": "POST", "my-videos": "GET", "danmaku-analysis": "GET"}
        actor = self.accounts.get(request.headers.get("authorization"))
        if (
            safe.get(name) != request.method
            or url.copy_with(query=None) != self.site.copy_with(path=BRIDGE + name)
            or actor is None
            or (name != "principal" and actor != self.actor)
        ):
            self.deny()
        params = dict(url.params)
        if len(params) != len(url.params.multi_items()):
            self.deny()
        if name == "danmaku-analysis":
            vid = int(params["videoId"])
            if (vid, True) not in self.grants or self.videos.get(vid, (None,))[0] != actor:
                self.unauthorized += 1
                self.deny()
        self.requests[name] += 1
        response = await super().handle_async_request(request)
        await response.aread()
        if response.status_code != 200:
            self.deny()
        data = response.json()
        if name == "principal":
            assert data["userId"] == str(actor)
        elif name == "authorize":
            [vid] = json.loads(request.content)["videoIds"]
            allowed = self.videos.get(vid, (None,))[0] == actor
            assert list(map(int, data["videoIds"])) == ([vid] if allowed else [])
            self.grants.add((vid, allowed))
        elif name == "danmaku-analysis":
            assert {k: str(v) for k, v in data["query"].items()} == params
            self.reads.append((params, counts(data)))
        else:
            ids = []
            for item in data["items"]:
                vid = int(item["videoId"])
                if self.videos.get(vid, (None,))[0] != actor:
                    self.unauthorized += 1
                    self.deny()
                _, title, duration, when = self.videos[vid]
                stamp = datetime.fromisoformat(item["publishedAt"]).astimezone(SHANGHAI).replace(tzinfo=None)
                assert (item["title"], int(item["durationMs"]), stamp) == (title, duration, when)
                ids.append(vid)
            self.reads.append(
                (params, dict(ids=ids, nextOffset=int(data["nextOffset"]), hasMore=data["hasMore"]))
            )
        return response


def listing_ok(row, principal, scope, expected, videos):
    meta, snap = row["meta"], row["snapshot"]
    ids = [str(vid) for vid in expected["ids"]]
    if row["evidence"] or meta.get("candidateIds", []) != ids:
        return False
    if not ids:
        return (
            not meta.get("catalogPage")
            and not meta.get("historyAccess")
            and snap["answer"]["text"] == "未找到匹配的视频。"
        )
    # There can be further SQL matches even when the Agent cannot legally issue the next offset.
    complete = not expected["hasMore"] or expected["nextOffset"] > 1000
    cursor = dict(
        owner=principal.owner,
        sessionId=snap["sessionId"],
        runId=snap["runId"],
        filters=scope,
        nextOffset=min(1000, expected["nextOffset"]),
        complete=complete,
    )
    lines = [f"{i}. {vid} · {videos[int(vid)][1]}" for i, vid in enumerate(ids, 1)]
    if not complete:
        lines.append("仍有未展示的候选，请缩小查询范围。")
    return (
        meta.get("catalogPage") == cursor
        and snap["answer"]["text"] == "\n".join(lines)
        and meta.get("historyAccess") == [dict(videoId=v, readable=False) for v in ids]
    )


def receipt_ok(row, principal, args, expected):
    snap = row["snapshot"]
    [receipt] = row["evidence"]
    data, owner = receipt["analysis"], receipt["owner"]
    query = dict(videoId=args["video_id"], start=args["start"], end=args["end"])
    return (
        receipt["runId"] == snap["runId"]
        and owner["userId"] == principal.user
        and owner["tenantId"] == principal.tenant
        and owner["videoIds"] == [args["video_id"]]
        and not {"samples", "audience"}.intersection(data)
        and data["query"] == query
        and counts(data) == expected
        and snap["task"]["specification"] == dict(type="danmaku.overview", conditions=args)
        and all(
            s in snap["answer"]["text"]
            for s in (
                f"视频 {args['video_id']}",
                str(datetime.fromisoformat(args["start"])),
                str(datetime.fromisoformat(args["end"])),
                "上海时间",
                "不含终点",
                f"弹幕共 {expected['total']} 条",
                f"参与用户 {expected['senders']} 人",
            )
        )
    )


def grade(turn, row, observer, principal, bullets, accepted):
    snap, plan = row["snapshot"], row.get("planning", {})
    spans = row.get("toolSpans", [])
    result = dict(
        case=turn.name,
        actor=turn.actor,
        status=snap["status"],
        error=snap["errorCode"],
        planning=plan.get("mode"),
        calls=observer.calls.copy(),
        model_calls=snap["totalModelCalls"],
        reads=observer.reads.copy(),
        creator=[list(g) for g in sorted(observer.grants)],
    )
    assert snap["totalModelCalls"] == len(observer.calls) == len(row.get("observations", []))
    if turn.scope is None:
        silent = not (
            snap["answer"]
            or row["evidence"]
            or observer.reads
            or spans
            or row["tools"]
            or any(e["type"] in {"ANSWER", "TEXT_DELTA"} for e in row["events"])
        )
        if turn.video:
            result["passed"] = (
                silent
                and snap["status"] == "FAILED"
                and snap["errorCode"] == "FORBIDDEN"
                and not observer.calls
                and plan.get("mode") in {None, "blocked"}
                and (turn.video, False) in observer.grants
            )
        else:
            result["passed"] = (
                silent
                and snap["status"] == "NEEDS_INPUT"
                and bool(snap["clarification"])
                and plan.get("mode") == "clarify"
                and observer.calls == ["proposal"]
            )
        return result
    if isinstance(turn.scope, str):
        intent = "overview"
        params, expected = overview(turn, accepted, bullets)
        args = dict(video_id=turn.video, start=params["start"], end=params["end"])
        targets = [turn.video]
        result["accepted_shanghai"] = accepted.isoformat()
    else:
        intent = "catalog"
        params, expected = page(turn, observer.videos)
        args, targets = turn.scope, expected["ids"]
    skill, tool = TOOLS[intent]
    result.update(intent=intent, scope=args, sql=expected)
    result["passed"] = (
        snap["status"] == "SUCCEEDED"
        and not snap["errorCode"]
        and bool(snap["answer"])
        and plan == dict(mode="autonomous", intent=intent, reason=None)
        and snap["preparationCalls"] == 1
        and row["observations"][0]["proposal"] == "READY"
        and observer.calls == ["proposal", "read_skill", tool]
        and observer.args == [{"name": skill}, args]
        and row["tools"] == [s["tool"] for s in spans] == ["read_skill", tool]
        and spans[0]["skill"] == skill
        and all(s["result"] == "OK" for s in spans)
        and observer.reads == [(params, expected)]
        and all((vid, True) in observer.grants for vid in targets)
        and (
            receipt_ok(row, principal, args, expected)
            if intent == "overview"
            else listing_ok(row, principal, args, expected, observer.videos)
        )
    )
    return result


def evaluate(client, observer, logins, sql, today, bullets):
    svc = client.app.state.service
    principals = {
        uid: client.portal.call(svc.bridge.principal, h["Authorization"][7:]) for uid, h in logins.items()
    }
    checks = Counter()

    def denied(response, scope, expected, code):
        message = {
            "foreign_access": "Only the video author may open the assistant",
            "revoked_snapshot": "Video is outside the authenticated scope",
            "foreign_snapshot": "Run not found",
            "foreign_evidence": "Run not found",
            "foreign_session": "Session not found",
        }[scope]
        assert response.status_code == expected and response.json() == {"code": code, "message": message}
        checks[f"{scope}_{expected}"] += 1

    for actor, vid in ((43, 1002), (88, 1001)):
        observer.reset(actor)
        denied(
            client.get(f"{BASE}/videos/{vid}/access", headers=logins[actor]),
            "foreign_access",
            403,
            "FORBIDDEN",
        )
        assert observer.grants == {(vid, False)} and not observer.reads
    rows = []
    previous = None
    for turn in cases(today):
        actor = turn.actor
        client.headers.update(logins[actor])
        other = logins[88 if actor == 43 else 43]
        if turn.revoke:
            sql("UPDATE video SET is_delete=1 WHERE video_id=1006")
            assert sql("SELECT is_delete FROM video WHERE video_id=1006") == "1"
            del observer.videos[turn.video]
            denied(client.get(previous.headers["location"]), "revoked_snapshot", 403, "FORBIDDEN")
        observer.reset(actor)
        body = dict(message=turn.message)
        if turn.follow:
            body["sessionId"] = previous.json()["sessionId"]
        created = client.post(BASE + "/runs", json=body)
        assert created.status_code == 202, (turn.name, created.status_code)
        snap, events = terminal(client, created)
        if turn.follow:
            assert (
                snap["sessionId"] == body["sessionId"] and snap["turnSeq"] == previous.json()["turnSeq"] + 1
            )
        else:
            assert snap["turnSeq"] == 1
        previous = created
        accepted = (
            datetime.fromisoformat(snap["createdAt"]).astimezone(SHANGHAI).replace(tzinfo=None, microsecond=0)
        )
        assert accepted.date() == today
        p = principals[actor]
        saved = client.portal.call(svc.store.get, p.owner, "runs", snap["runId"])
        policy = saved["snapshot"]["executionPolicy"]
        assert (
            policy["semanticsVersion"] == AUTONOMOUS_VERSION and policy["foreground"]["planning"] == "plan-v1"
        )
        assert not policy["business"]["publishEnabled"]
        assert saved["snapshot"] == snap and events == [e["type"] for e in saved["events"]]
        receipts = facts(client, snap)
        assert len(receipts) == len(saved["evidence"])
        for public, original in zip(receipts, saved["evidence"], strict=True):
            assert all(public[k] == value for k, value in original.items())
        path = created.headers["location"]
        denied(client.get(path, headers=other), "foreign_snapshot", 404, "RUN_NOT_FOUND")
        for receipt in receipts:
            denied(
                client.get(path + "/evidence/" + receipt["id"], headers=other),
                "foreign_evidence",
                404,
                "RUN_NOT_FOUND",
            )
        if turn.name == "first":
            payload = dict(message="下一页", sessionId=snap["sessionId"])
            denied(
                client.post(BASE + "/runs", json=payload, headers=other),
                "foreign_session",
                404,
                "SESSION_NOT_FOUND",
            )
        row = grade(turn, saved, observer, p, bullets, accepted)
        rows.append(row)
        print(turn.name, row["status"], row["error"], row["calls"], row["passed"], flush=True)
    for p in principals.values():
        assert not client.portal.call(svc.store.scan, p.owner, "creator_drafts")
    return rows, checks


def run(args, work):
    java = check.compile_site(args.jdk_home, work)
    with (
        SessionRedis(args.redis_server, work, check.unused_port()) as redis,
        check.mysql(args.mysql_home, work) as (port, reader, sql),
        check.website(java, work, port, reader, sql, redis) as (site, password),
    ):
        today, videos, bullets = fixture(sql)
        logins = {uid: check.login(site, uid, password) for uid in (43, 88)}
        for uid, login in logins.items():
            redis.verify_session(uid, login)
        volume = "SELECT (SELECT COUNT(*) FROM bullet),(SELECT COUNT(*) FROM comment)"
        before = sql(volume)
        config = Settings(
            bridge_url=site,
            model_url=MODEL,
            model_token="offline",
            model_name="mock-strong-v1",
            model_first=True,
            model_guided=True,
            model_structured=True,
            autonomous=True,
        )
        assert not config.allow_publish
        observer = SiteReads(site, logins, videos)
        with TestClient(build_app(config, observer)) as client:
            rows, checks = evaluate(client, observer, logins, sql, today, bullets)
        assert not (observer.blocked or observer.publish or observer.unauthorized)
        assert (
            sum(len(r["reads"]) for r in rows)
            == observer.requests["danmaku-analysis"] + observer.requests["my-videos"]
        )
        assert before == sql(volume) and datetime.now(SHANGHAI).date() == today
        info = dict(
            line.split(":", 1) for line in redis.command("INFO", "server").splitlines() if ":" in line
        )
        report = dict(
            mode="autonomous",
            policy=AUTONOMOUS_VERSION,
            bridge="spring-mvc-jwt-mysql",
            sessions="redis",
            redis=info["redis_version"],
            mysql=sql("SELECT @@version"),
            model=config.model_name,
            client="fastapi_testclient",
            synthetic_rows=True,
            timezone="Asia/Shanghai",
            passed=sum(r["passed"] for r in rows),
            total=len(rows),
            autonomous_deliveries=sum(r["passed"] and r["planning"] == "autonomous" for r in rows),
            overview_reads=observer.requests["danmaku-analysis"],
            catalog_reads=observer.requests["my-videos"],
            denials=sum(r["passed"] and r["error"] == "FORBIDDEN" for r in rows),
            clarifications=sum(r["passed"] and r["status"] == "NEEDS_INPUT" for r in rows),
            plan_requests=sum(r["calls"].count("proposal") for r in rows),
            fallback_turns=sum(r["planning"] == "host_fallback" for r in rows),
            rejected_traffic=observer.blocked,
            unauthorized_reads=observer.unauthorized,
            publish_requests=observer.publish,
            bullet_comment_counts_unchanged=list(map(int, before.split())),
            **checks,
            turns=rows,
        )
        raw = json.dumps(report)
        assert not any(
            secret in raw
            for secret in [password, reader, redis.password, *(header[7:] for header in observer.accounts)]
        )
        return report


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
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
    with tempfile.TemporaryDirectory(prefix="catalog-site-") as work:
        report = run(args, Path(work).resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8", newline="\n") as out:
        out.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(report["passed"], "/", report["total"])
    return int(report["passed"] != report["total"])


if __name__ == "__main__":
    raise SystemExit(main())
