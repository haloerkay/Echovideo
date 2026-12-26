"""Compare local preparation contracts with the bundled Java resources and fixed dates."""

import hashlib
import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from test_business import turn
from test_guard_planning_v7 import demo as demo
from test_windows_v5 import END, task

from echoagent import catalog, ledger, native_dialog, query, video_discovery, windows
from echoagent.business import SHANGHAI, Business
from echoagent.config import Settings
from echoagent.contracts import AgentError, Principal
from echoagent.feedback.workflow import collection_window
from echoagent.service import Service

ROOT = Path(__file__).resolve().parents[2]
CUSTOM = dict(id="site-help", version="1", questions=["如何使用运营助手"], text="请先说明创作目标。")
SITE = "https://bridge.invalid"


@pytest.mark.parametrize("mode", ["demo", "business"])
def test_faq_exact_questions_versions_and_answers(mode):
    source = ROOT / f"EchoVideo/agent/src/main/resources/faq/{mode}.json"
    rows = json.loads(source.read_text("utf-8"))
    expected = {
        question: (row["id"], row["version"], row["text"]) for row in rows for question in row["questions"]
    }
    assert query._CATALOG[mode] == expected
    svc = SimpleNamespace(bridge=SimpleNamespace(base_url=None if mode == "demo" else SITE))
    for question, entry in expected.items():
        assert query.faq_match(svc, " " + question + " ") == entry
        assert not query.faq_match(svc, question + "顺便分析评论")


async def test_custom_faq_is_an_immutable_replacement_pinned_to_startup(tmp_path, monkeypatch):
    path = tmp_path / "business.json"
    path.write_text(json.dumps([CUSTOM]), "utf-8")
    monkeypatch.setenv("ECHO_MODE", "business")
    monkeypatch.setenv("ECHO_BRIDGE_URL", SITE)
    monkeypatch.setenv("ECHO_FAQ_FILE", str(path))
    settings = Settings.env()
    assert str(path) not in repr(settings) and CUSTOM["text"] not in repr(settings)
    ordinary = Settings(bridge_url=SITE)
    assert "faq" not in ledger.policy(ordinary, None, 0, 1)["business"]["resources"]
    original = ledger.policy(settings, None, 0, 1)
    assert original["business"]["resources"]["faq"] == hashlib.sha256(path.read_bytes()).hexdigest()
    path.write_text(json.dumps([{**CUSTOM, "version": "2"}]), "utf-8")
    newer = Settings.env()
    assert ledger.policy(newer, None, 0, 1)["contentHash"] != original["contentHash"]
    key = CUSTOM["questions"][0]
    with pytest.raises(TypeError):
        settings.faq_entries[key] = ("x", "1", "oops")
    assert settings.faq_entries[key][1] == "1" and newer.faq_entries[key][1] == "2"

    def request(req):
        assert req.url.path.endswith("/principal")
        return httpx.Response(200, json={"tenantId": "site", "userId": "12"})

    svc = Service(settings, httpx.MockTransport(request))
    await svc.start()
    try:
        assert not query.faq_match(svc, "你能做什么")
        assert not query.faq_match(svc, key + "？")
        row = await turn(svc, await svc.bridge.principal("visitor"), key)
        snap = row["snapshot"]
        assert snap["route"] == "FAQ" and snap["answer"]["text"] == CUSTOM["text"]
        assert snap["faqId"] == "site-help" and snap["faqVersion"] == "1"
        assert not snap["totalModelCalls"] and not row["tools"]
    finally:
        await svc.close()


@pytest.mark.parametrize(
    "entries",
    [[], {}, [CUSTOM, CUSTOM], [CUSTOM, {**CUSTOM, "id": "other"}]]
    + [
        [{**CUSTOM, **change}]
        for change in (
            dict(id="a b"),
            dict(version=2),
            dict(version="v" * 41),
            dict(questions=[]),
            dict(questions=["x", " x "]),
            dict(questions=[None]),
            dict(questions=["😀" * 1001]),
            dict(text=" "),
            dict(text="😀" * 4001),
            dict(extra=True),
        )
    ],
)
def test_invalid_faq_fails_at_startup(tmp_path, entries):
    path = tmp_path / "business.json"
    path.write_text(json.dumps(entries), "utf-8")
    with pytest.raises(ValueError, match="Invalid ECHO_FAQ_FILE"):
        Settings(bridge_url=SITE, faq_file=str(path))


@pytest.mark.parametrize(
    "content", [None, b"{invalid", b'[{"id":"a","id":"b"}]', b"\x80", b" " * (2**20 + 1)]
)
def test_unusable_file_is_not_silently_ignored(tmp_path, content):
    path = tmp_path / "business.json"
    if content is not None:
        path.write_bytes(content)
    with pytest.raises(ValueError, match="Invalid ECHO_FAQ_FILE"):
        Settings(bridge_url=SITE, faq_file=str(path))
    with pytest.raises(ValueError, match="requires business mode"):
        Settings(faq_file=str(path))


def test_skill_activation_grants_only_active_plan_and_resource_codepoints(monkeypatch):
    name = "video-metrics"
    grant = {"query_video_metrics", "analyze_video_content"}
    text = "甲🦆乙"
    key = "metric-semantics"
    monkeypatch.setitem(catalog.REFERENCES, name, {key: text})
    entry = catalog.read_skill({"name": name}, set(), grant)
    assert entry["skill"]["tools"] == entry["tools"] == ["query_video_metrics"]
    assert [row["name"] for row in entry["tool_schemas"]] == ["query_video_metrics"]
    assert (
        entry["tool_schemas"][0]["inputSchema"]
        == catalog.BASELINE["tools"]["query_video_metrics"]["inputSchema"]
    )
    digest = hashlib.sha256(text.encode()).hexdigest()
    assert entry["resources"] == [dict(name=key, length=3, total_chars=3, sha256=digest)]
    args = dict(name=name, resource=key, offset=1, limit=1)
    legacy = catalog.read_skill(args, {name}, grant)
    assert legacy["page"] == dict(text="🦆", complete=False, next_offset=2)
    active = catalog.read_skill(args, {name}, grant, adaptive=True)
    assert (
        active["page"]
        == legacy["resource_page"]
        == dict(content="🦆", offset=1, next_offset=2, total_chars=3, has_more=True, sha256=digest)
    )
    last = catalog.read_skill(dict(args, offset=3), {name}, grant, adaptive=True)
    assert last["page"]["content"] == "" and not last["page"]["has_more"]


@pytest.mark.parametrize("offset,limit", [(-1, 1), (True, 1), (10000, 1), (0, False), (0, 0), (0, 4097)])
def test_skill_paging_limits(offset, limit):
    args = dict(name="video-metrics", resource="metric-semantics", offset=offset, limit=limit)
    with pytest.raises(AgentError, match="INVALID_ARGUMENTS"):
        catalog.read_skill(args, {"video-metrics"}, set())


@pytest.mark.parametrize(
    "phrase", ["本周一条评论", "本礼拜一篇报告", "这周三条评论", "本周2条评论", "本周一共"]
)
def test_measure_after_current_week_does_not_select_a_weekday(phrase):
    normalized = windows.normalize(phrase, END.date())
    assert windows.parse(normalized, END) == (datetime(2026, 1, 5), END)


@pytest.mark.parametrize(
    "phrase", ["本周三四", "本周末", "本周日", "本周六", "本周四", "本周的周三", "本礼拜末"]
)
def test_invalid_weekly_scope_no_fallback(phrase):
    with pytest.raises(AgentError, match="INVALID_ANALYSIS_RANGE"):
        windows.parse(windows.normalize(phrase, END.date()), END)


@pytest.mark.parametrize("phrase", ["发布后头两天", "上传视频后的前2天", "上线后最初两天", "投稿后首二天"])
def test_publication_window_keeps_the_instant_and_local_date(phrase):
    row = replace(task("视频1001" + phrase + "的评论"), published_at="2025-12-31T23:57:22.977Z")
    assert collection_window(row, row.message) == ("2026-01-01T07:57:22", "2026-01-03T07:57:22")


@pytest.mark.parametrize(
    "phrase",
    [
        "发布后前零天",
        "发布后前0天",
        "发布后头31天",
        "发布后前两天和上线前3天",
        "发布后头3天和昨天",
        "发布后前3天和全部历史",
        "不看发布后头3天",
        "发布后那几天",
        "上线早期",
        "刚发那阵子",
    ],
)
def test_publication_conflicts_and_invalid_bounds(phrase):
    with pytest.raises(AgentError, match="INVALID_ANALYSIS_RANGE"):
        collection_window(replace(task(phrase), published_at="2026-01-01T02:00:00Z"), phrase)


@pytest.mark.parametrize(
    "value", [None, "not-a-date", "2026-01-01T01:00:00", "2026-01-08T05:00:00Z", "2025-12-01T01:00:00Z"]
)
def test_unknown_or_incomplete_publication_range(value):
    with pytest.raises(AgentError, match="INVALID_ANALYSIS_RANGE"):
        windows.publication_span("发布后头两天", value, END)


@pytest.mark.parametrize(
    "message,title",
    [
        ("讲木榫的视频", "木榫"),
        ("摔100次测露营灯的视频", "摔100次 露营灯"),
        ("我那条摇两百次测保温壶的视频", "摇两百次 保温壶"),
        ("帮我看下各国龙的 AI 形象大比拼这期视频的留言", "各国龙的 AI 形象大比拼"),
        ("顺手把第一集近30天的评论", "第一集"),
        ("顺道把第3期也找出来看看评价", "第3期"),
        ("帮我查倒推那条葱烧豆腐视频的评论", "葱烧豆腐"),
    ],
)
def test_spoken_titles(message, title):
    assert native_dialog.spoken_scope(message).title == title


@pytest.mark.parametrize(
    "message",
    [
        "视频创作应该怎么做",
        "就是现在的视频",
        "分析视频1001昨天的评论",
        "请看1001这条视频第十二秒到第十六秒的镜头",
        "1001这个作品昨天的弹幕数",
        "查1002号视频前天的评论",
        "分析这个视频上周的评论",
        "帮我筛选作品",
        "查看我的视频",
        "本周的视频",
        "同一个视频",
        "第一部视频前天呢",
        "刚说的视频昨天呢？",
        "最初那条视频，还是大前日",
        "最早那条视频改查昨天",
        "最初那个作品改查昨天",
        "还是头一次问的日期。",
        "第一轮统计的日期呢",
        "最早那次查的日期",
        "查《小鸭》的评论",
    ],
)
def test_no_implicit_catalog_search_for_ambiguous_requests(message):
    assert native_dialog.spoken_scope(message) is None


async def test_publication_week_and_feedback_date_separate(demo, monkeypatch):
    _, svc, p = demo
    original = svc.bridge.search
    calls = []

    async def search(actor, **params):
        calls.append(params)
        result = await original(actor, query="第二集")
        result["items"][0]["publishedAt"] = "2026-01-03T00:00:00Z"
        return result

    monkeypatch.setattr(svc.bridge, "search", search)
    row = replace(task("分析我上周那个小鸭视频昨天的评论"), principal=p)
    bound = await native_dialog.resolve(svc, row)
    assert calls == [dict(query="小鸭", start=datetime(2025, 12, 29).date(), end=datetime(2026, 1, 5).date())]
    assert bound.context["videoId"] == "1002"
    assert collection_window(bound, bound.message) == ("2026-01-07T00:00:00", "2026-01-08T00:00:00")


async def test_spoken_title_multiple_hits_and_confirmation(demo):
    run, _, _ = demo
    ask = await run("查我那个小鸭视频昨天的弹幕数")
    assert ask["snapshot"]["status"] == "NEEDS_INPUT"
    assert ask["meta"]["candidateIds"] == ["1002", "1001"]
    selected = await run("第二条", ask)
    assert selected["snapshot"]["status"] == "SUCCEEDED"
    assert selected["evidence"][0]["data"]["videoId"] == 1001


async def test_verified_series_context_narrows_episode_search(demo, monkeypatch):
    run, svc, p = demo
    prior = await run("查视频1002昨天的弹幕数")
    original = svc.bridge.search
    calls = []

    async def search(actor, **args):
        calls.append(args.get("query"))
        if args:
            result = await original(actor, query="演示视频")
            result["items"][0]["title"] = "小鸭日常 第一集"
            return result
        return await original(actor)

    monkeypatch.setattr(svc.bridge, "search", search)
    row = await run("查第一集昨天的弹幕数", sessionId=prior["snapshot"]["sessionId"])
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert calls == [None, "小鸭日常 第一集"]
    assert row["evidence"][0]["data"]["videoId"] == 1001


async def test_direct_id_publication_requires_owner_and_exact_video():
    calls = []

    def handler(req):
        calls.append(req.url.path.split("/")[-1])
        if calls[-1] == "authorize":
            return httpx.Response(200, json={"videoIds": ["1001"]})
        assert req.url.params["videoId"] == "1001"
        return httpx.Response(
            200, json=dict(videoId="1001", title="讲解", publishedAt="2026-01-01T10:00:00Z")
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        bridge = Business(SITE, client)
        svc = SimpleNamespace(bridge=bridge)
        row = replace(task("分析视频1001发布后头两天的评论"), principal=Principal("site", "12", "local"))
        bound = await native_dialog.resolve(svc, row)
        assert calls == ["authorize", "video-context"]
        assert collection_window(bound, bound.message) == ("2026-01-01T18:00:00", "2026-01-03T18:00:00")
        assert "published_at" not in bound.read_scope()
        await native_dialog.resolve(svc, replace(row, message="分析视频1001昨天的评论"))
        assert calls == ["authorize", "video-context"]


async def test_page_cannot_extend_author_permission(demo):
    _, svc, p = demo
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await video_discovery.with_publication(
            svc.bridge, replace(task("分析视频2001发布后头三天的反馈"), principal=p)
        )


async def test_real_graph_publication_day_feedback_and_mismatched_page(demo):
    run, svc, p = demo
    row = await run("分析视频1001发布后头两天的评论")
    assert row["snapshot"]["status"] == "SUCCEEDED"
    span = row["evidence"][0]["feedback"]["request"]
    since = (await video_discovery.context(svc.bridge, p, "1001"))["publishedAt"]
    start = datetime.fromisoformat(since).astimezone(SHANGHAI).replace(tzinfo=None)
    assert span["start"] == start.isoformat()
    assert span["end"] == (start + timedelta(days=2)).isoformat()
    assert span["sources"] == ["COMMENT"]
    wrong = await run("查询我那个第二集视频昨天的弹幕数", context={"videoId": "1001"})
    assert wrong["snapshot"]["status"] == "NEEDS_INPUT" and not wrong["evidence"]


async def test_fuzzy_title_is_a_candidate_and_cannot_be_used_as_authorization(demo, monkeypatch):
    run, svc, _ = demo
    original = svc.bridge.search

    async def fuzzy(actor, **params):
        return await original(actor, query="第二集")

    monkeypatch.setattr(svc.bridge, "search", fuzzy)
    candidate = await run("查我那个小猫视频昨天的弹幕数")
    assert candidate["snapshot"]["status"] == "NEEDS_INPUT"
    assert candidate["meta"]["candidateIds"] == ["1002"]
    assert not candidate["evidence"]
    bad_week = await run("查我昨天那个小鸭视频昨天的弹幕数")
    assert bad_week["snapshot"]["errorCode"] == "INVALID_EVIDENCE" and not bad_week["evidence"]
    mixed = await run("查我那个小鸭视频和小猫视频昨天的弹幕数")
    assert mixed["snapshot"]["status"] == "NEEDS_INPUT" and not mixed["evidence"]
