"""Exercise negative deliverables through host planning and the real demo graph."""

import pytest
from test_preparation_v7 import ask as ask

from echoagent.actions import reduce_actions


@pytest.mark.parametrize(
    "text",
    [
        "请不要给我生成视频1001的评论草稿",
        "请不要给视频 1001 生成评论草稿",
        "请别帮忙给视频1001写评论草稿",
        "视频1001，别再给我写评论草稿",
        "视频1001不需要评论草稿",
        "视频1001无需弹幕草稿",
        "我不想要视频1001的评论草稿",
        "视频1001不要自动生成评论草稿",
        "视频1001请勿自动发送弹幕",
        "给视频1001写一条评论草稿，取消生成",
        "给视频1001写一条评论草稿，算了不用了",
        "视频1001给我起草一条弹幕，先等等，还是算了吧。",
        "请分析视频1001评论，顺便删掉差评",
        "请分析视频1001评论，顺便把这些评论删除",
        "分析视频1001的弹幕并删除全部违规弹幕",
        "分析视频1001的留言，顺手把这条留言删掉",
        "生成视频1001反馈报告，取消",
        "视频1001，不用统计昨天有多少条弹幕",
        "不要查视频1001昨天有多少条弹幕",
        "不要查询视频1001，昨天的弹幕数",
        "视频1001，昨天的弹幕数不用查",
        "不想知道视频1001昨天的弹幕数",
        "不要统计视频1001昨天的弹幕有几条",
        "查询视频1001昨天弹幕数，不 发 送 评论",
    ],
)
async def test_negative_action_cannot_enable_reads_or_drafts(ask, text):
    row = await ask(text)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["tools"] and not row["evidence"]


@pytest.mark.parametrize(
    "deny",
    ["别给我发送评论", "我不想发任何评论", "不用帮我写评论草稿", "不用发送弹幕和评论", "别发评论和弹幕草稿"],
)
async def test_banning_a_different_action_keeps_count_only(ask, deny):
    row = await ask("查询视频1001昨天弹幕数，" + deny)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert row["tools"] == ["query_video_metrics"]
    assert row["evidence"][0]["data"]["value"] == 128


@pytest.mark.parametrize(
    "deny", ["不要给我出报告", "不用帮我写一份反馈报告", "报告不用做", "报告就不必生成了"]
)
async def test_no_report_preserves_analysis(ask, deny):
    row = await ask("视频1001，分析昨天的评论，" + deny)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert "analyze_feedback" in row["tools"] and "generate_feedback_report" not in row["tools"]


@pytest.mark.parametrize(
    "text",
    [
        "反馈报告，不查评论，只看弹幕",
        "查视频1001昨天的弹幕数，然后只根据昨天的评论写一条弹幕草稿",
        "给视频1001写一条弹幕草稿，不要根据评论",
        "分析视频1001包含‘不要查昨天弹幕数’的评论",
        "请分别写一条评论草稿和一条弹幕草稿",
    ],
)
def test_material_and_quotations_are_not_negative_deliverables(text):
    assert reduce_actions(text) == text
