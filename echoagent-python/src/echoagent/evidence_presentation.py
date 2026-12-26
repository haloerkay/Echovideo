"""AnswerNote coverage disclosures derived solely from admitted, bound receipts."""

import re
from datetime import date, datetime

from .business import valid_id

ZONE = "Asia/Shanghai"
_STAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-5][0-9])"
)


def _note(label, text, stamp):
    # Some older cached receipts have no timestamp. Never substitute the delivery time.
    if not isinstance(stamp, str) or not _STAMP.fullmatch(stamp):
        return
    try:
        datetime.fromisoformat(stamp)
    except ValueError:
        return
    return dict(label=label, text=text, updatedAt=stamp, timezone=ZONE)


def _bounds(value):
    if isinstance(value, dict):
        a, b = value.get("startMs"), value.get("endMs")
        if type(a) is type(b) is int and 0 <= a < b < 2**63:
            return f"{a / 1000.0}–{b / 1000.0} 秒"


def _metric(data):
    if (
        data.get("source") != "mysql:bullet:retained-persisted-v1"
        or data.get("timezone") != ZONE
        or data.get("demo") is not False
        or not valid_id(str(data.get("videoId")))
    ):
        return
    day = data.get("date")
    try:
        if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
            return
    except ValueError:
        return
    return _note(
        f"视频{data['videoId']} · {day}",
        "按创建日期统计当前保留的已入库弹幕；不含已删除记录，也不代表全部已发送弹幕。",
        data.get("dataAsOf"),
    )


def _lookup(value):
    if value.get("operation") == "read_report":
        return _note(
            "历史报告参考",
            "仅代表原报告的数据时点与范围，不代表当前状态；历史观点与建议仍需结合新情况判断。",
            value.get("readAt"),
        )
    if value.get("operation") == "search_my_videos":
        return _note(
            "作者视频候选",
            "仅查询作者视频元数据，未读取视频内容，也不表示已选定分析对象。",
            value.get("readAt"),
        )


def _feedback(value):
    request = value.get("request")
    if not isinstance(request, dict) or not valid_id(str(request.get("videoId"))):
        return
    method = value.get("method")
    mode = method.get("analysis_mode") if isinstance(method, dict) else None
    if value.get("status") == "NO_FEEDBACK" or mode == "NO_FEEDBACK":
        return
    text = "基于固定快照，统计由代码核对。作者发言单列，父评论语境不重复计数。"
    if mode == "REPRESENTATIVE_LLM":
        text += "主题仅依据代表材料，不能据此推断全量占比。"
    elif mode in ("DIRECT_LLM", "BATCH_LLM"):
        text += "主题与建议由模型生成。"
    if value.get("historical") is True:
        text += "仅代表原快照的数据时点与范围，不代表当前状态。"
    scope = value.get("scope")
    if isinstance(scope, dict) and scope.get("grounding") == "VIDEO_GROUNDED":
        text += "视频采样不证明未覆盖的声音、动作或因果。"
    return _note(f"视频{request['videoId']} · 反馈分析", text, value.get("dataAsOf", value.get("data_as_of")))


def _transcript(value):
    bounds = _bounds(value.get("requested"))
    fragments = value.get("fragments")
    if not bounds or not isinstance(fragments, list):
        return
    text = f"读取范围 {bounds}。"
    if value.get("status") == "NO_AUDIO_TRACK":
        text += "视频源没有音轨，无法核实对白。"
    elif not fragments:
        text += "该范围暂无可核实的转写，无法确认对白。"
    else:
        text += "仅依据可用音频转写，未核实板书、公式或图示；转写可能有误。"
        if value.get("missingRanges"):
            text += "部分范围缺少可用证据。"
        if any(isinstance(f, dict) and f.get("precision") == "CLIP" for f in fragments):
            text += "时间定位为整段精度，不能视为逐句定位。"
    return _note("音频转写", text + "处理范围不代表知识点完整覆盖。", value.get("readAt"))


def _video(value):
    bounds, frames = _bounds(value), value.get("sampledAtMs")
    if not bounds or not isinstance(frames, list) or not frames:
        return
    text = f"分析范围为 {bounds}，仅采样{len(frames)}帧，可能遗漏画面变化，不能代表逐帧或连续动作分析。"
    transcript = value.get("transcript")
    if not isinstance(transcript, str) or not transcript.strip():
        text += "本次仅依据画面，不能据此判断对白或音效。"
    else:
        text += "音频转写仅覆盖该区间。"
        if value.get("transcriptPrecision") == "CLIP":
            text += "未提供逐句时间定位。"
    return _note("画面分析", text + " 具体内容和时间点请结合视频核对。", value.get("analyzedAt"))


_PRESENTERS = dict(
    lookup=_lookup, feedback=_feedback, data=_metric, transcript=_transcript, videoContent=_video
)


def notes(evidence):
    """Preserve evidence order, including one note per day or sampled interval."""
    result = []
    for fact in evidence:
        for kind, build in _PRESENTERS.items():
            value = fact.get(kind)
            if isinstance(value, dict) and (note := build(value)):
                result.append(note)
    return result
