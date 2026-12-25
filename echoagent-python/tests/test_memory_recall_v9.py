"""Exercise owner intent, audience feedback and context boundaries independently of model scores."""

import pytest
from test_memory_semantic_v7 import STYLE, options
from test_memory_v3 import add, fixture, run
from test_recall_v7 import item, submitted

from echoagent import memory_recall, memory_semantic

FRAME = "直播预告习惯做竖版构图"
VOICE = "面对观众的批评，一般先致谢再沟通"
BACKUP = "原片我会同步到存储卡"
READING = "午休我喜欢看连环画"


@pytest.fixture
def local_only(monkeypatch):
    async def stop(*args):
        pytest.fail("unexpected embedding request")

    monkeypatch.setattr(memory_semantic, "_request", stop)


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("按我的习惯拍练习片，选哪个画幅？", FRAME),
        ("如何回这条差评，才像我平常的语气？", VOICE),
        ("有粉丝提出质疑，照我的习惯怎么答复？", VOICE),
        ("午休时看点啥好？", READING),
        ("我的拍摄原始素材一般放哪？", BACKUP),
        ("还记得我平时的原片存在哪吗？", BACKUP),
        ("我平时午休爱看什么？", READING),
    ],
)
async def test_personal_questions_select_one_anchor_without_a_second_guess(local_only, prompt, expected):
    choices = [item(text, seq) for seq, text in enumerate([FRAME, VOICE, BACKUP, READING])]
    result = await memory_recall.for_chat(prompt, None, [], choices, options(8011))
    assert [row["content"]["text"] for _, row in result] == [expected]


@pytest.mark.parametrize(
    "prompt",
    [
        "过滤出含有字幕建议的留言",
        "帮我筛选新视频下面的质疑",
        "统计最近有几个观众讨论字幕搭配",
        "哪些观众的字幕建议被选中了？",
        "看看字幕建议的点赞量",
        "按时间排序列出粉丝给的字幕建议",
        "查一下这条视频的字幕是否被修改",
        "这期视频推荐页的字幕显示不全",
        "这周哪个视频被平台推荐了？",
        "解释推荐系统怎么为视频选字幕",
        "其他主播一般怎么选字幕？",
        "给另一位作者的直播视频搭配字幕",
        "游客建议给视频加字幕，这是谁提议的？",
        "帮我看看粉丝怎么评价直播字幕",
        "把评论里的字幕建议提取出来",
    ],
)
async def test_feedback_and_metrics_do_not_use_owner_or_page_preferences(local_only, prompt):
    choices = [
        item("字幕用手写体"),
        item(VOICE, 2),
        item("少用花字", 3, "VIDEO", "101"),
        item("标题醒目", 4, "TOPIC", "live"),
        item(STYLE, 5),
    ]
    for page, suffix in [(None, ""), ("101", " #直播#")]:
        picked = await memory_recall.for_chat(
            prompt + suffix, page, [{"id": "live", "name": "直播"}], choices, options(8011)
        )
        assert picked == [(2, choices[-1])]


@pytest.mark.parametrize(
    "prompt", ["我通常怎么处理新的投诉？", "我一般在哪儿存课件？", "我的播客偏好是什么？"]
)
async def test_profile_lookup_with_no_matching_detail_never_sends_other_interests(local_only, prompt):
    assert not await memory_recall.for_chat(prompt, None, [], [item(READING)], options(8011))


async def test_no_open_ended_profile_dump_for_replies_or_quoted_material(local_only):
    prefs = [item(BACKUP), item(READING, 2)]
    for prompt in ("给我灵感", "给我一些创意"):
        assert not await memory_recall.for_chat(prompt, None, [], prefs, options(8011), contextual=True)
        assert not await memory_recall.for_chat(f"“活动通知”{prompt}", None, [], prefs, options(8011))
        assert len(await memory_recall.for_chat(prompt, None, [], prefs, options(8011))) == 2


async def test_lookup_and_creative_request_still_need_visible_authorized_scopes(local_only):
    candidates = [
        item(VOICE, 1, "VIDEO", "2"),
        item(VOICE, 2, "TOPIC", "channel"),
        item(READING, 3),
    ]
    assert not await memory_recall.for_chat(
        "按我的口吻怎么回复质疑？", "1", [{"id": "channel", "name": "质疑"}], candidates, options(8011)
    )
    assert await memory_recall.for_chat(
        "按我的口吻怎么回复质疑？ #质疑#",
        "1",
        [{"id": "channel", "name": "质疑"}],
        candidates,
        options(8011),
    ) == [(0, candidates[1])]


@pytest.mark.parametrize(
    "prompt", ["这次只看附件，帮我选字幕", "不按我的口吻，如何回复差评？", "仅用本条消息给建议"]
)
async def test_explicit_source_limits_precede_style_and_intent(local_only, prompt):
    choices = [item(VOICE), item("字幕用手写体", 2), item(STYLE, 3)]
    assert not await memory_recall.for_chat(prompt, None, [], choices, options(8011))


async def test_creator_format_reaches_the_model_and_reference_once():
    async with fixture() as (client, service, requests, _, ready):
        ready.set()
        wanted = await add(client, FRAME)
        await add(client, BACKUP)
        path = await run(client, service, "照我的偏好给短片选个画幅")
        assert submitted(requests[-1]) == [FRAME]
        refs = (await client.get(path + "/memory")).raise_for_status().json()["items"]
        assert [r["id"] for r in refs] == [wanted]


@pytest.mark.parametrize(
    "prompt",
    [
        "有位粉丝建议改一下字幕，我只想知道他是哪天留言的",
        "客观统计这次字幕方案的推 荐 量",
        "请把这几条提到字幕的建议筛\u200b选出来",
        "按朋友的喜好给我推荐字幕颜色",
        "我喜欢有趣的字幕。",
        "字幕是创作者选的还是系统选的？",
        "我拍摄了一期字幕制作教程。",
    ],
)
async def test_lexical_mentions_are_not_recommendation_requests(local_only, prompt):
    choices = [item("字幕爱用青色"), item(STYLE, 2)]
    assert await memory_recall.for_chat(prompt, None, [], choices, options(8011)) == [(2, choices[1])]


async def test_reply_preferences_for_praise_and_complaints_do_not_mix(local_only):
    praise = item("回复好评我会加一个笑脸")
    complaint = item("回复差评我会先致歉", 2)
    choices = [praise, complaint]
    for prompt, expected in [
        ("照我的口吻怎么回应观众的表扬？", praise),
        ("按我的习惯怎样回复网友的投诉？", complaint),
    ]:
        assert await memory_recall.for_chat(prompt, None, [], choices, options(8011)) == [(2, expected)]


async def test_profile_lookup_is_not_a_page_edit_or_an_isolated_keyword(local_only):
    choices = [item("字幕用标准字体"), item("强调重点词", 2, "VIDEO", "22")]
    result = await memory_recall.for_chat("我的字幕平时用什么字体？", "22", [], choices, options(8011))
    assert result == [(2, choices[0])]
    assert not await memory_recall.for_chat("字幕", None, [], choices, options(8011), contextual=True)
    assert await memory_recall.for_chat("字幕", None, [], choices, options(8011)) == [(2, choices[0])]


async def test_contextual_creation_can_still_select_a_relevant_visible_page(local_only):
    choices = [
        item("多用特写", 1, "VIDEO", "22"),
        item("多用远景", 2, "VIDEO", "23"),
        item("我喜欢演奏小提琴", 3),
    ]
    assert await memory_recall.for_chat(
        "这个视频的脚本怎么写？", "22", [], choices, options(8011), contextual=True
    ) == [(1, choices[0])]


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("地铁上读小说还是听专辑", ["book"]),
        ("仅按我平时的偏好推荐小说", ["book"]),
        ("我想在地铁上听历史节目，有什么推荐？", ["show"]),
        ("请讲讲小说的演变历史", []),
        ("这档历史节目里提到了哪些人物？", []),
    ],
)
def test_choice_and_history_subjects_are_distinct_from_factual_history(prompt, expected):
    choices = [item("读小说爱看经典作品", mid="book"), item("历史节目偏好考古故事", mid="show")]
    assert [v["id"] for _, v in memory_recall.select(prompt, None, [], choices)] == expected


@pytest.mark.parametrize(
    "prompt", ["写一段以‘剧院’结尾的文字", "推荐一下“地下室”这个词的拼写", "推荐一个`memo`的释义"]
)
async def test_material_dependent_query_does_not_send_a_stripped_fragment(local_only, prompt):
    assert not await memory_recall.for_chat(prompt, None, [], [item(READING)], options(8011))


async def test_opposite_feedback_cannot_be_reintroduced_by_embedding(local_only):
    choices = [item("我习惯对投诉公开致歉")]
    assert not await memory_recall.for_chat("怎么回复粉丝的表扬？", None, [], choices, options(8011))


async def test_audience_reply_preferences_are_not_candidates_for_local_embedding(local_only):
    choices = [item("处理观众的质疑时一般先解释情况"), item("有粉丝私信时我会及时回复", 2)]
    assert not await memory_recall.for_chat("帮我推荐一部长篇小说", None, [], choices, options(8011))
