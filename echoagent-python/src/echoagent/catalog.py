"""Pinned definitions. The skill directory is local data, never a model-selected path."""

import hashlib
import json
import re
from copy import deepcopy
from datetime import date
from importlib.resources import files

from .business import MAX_LONG, java_length
from .contracts import AgentError

BASELINE = json.loads(files("echoagent").joinpath("baseline.json").read_text(encoding="utf-8"))
TOOLS = frozenset(BASELINE["tools"])
GENERAL = {"read_skill", "ask_clarification"}
SKILLS = {k: frozenset(v["tools"]) for k, v in BASELINE["skills"].items()}

# Short local instructions, independent of upstream prompts. Names and grants are pinned.
GUIDES = {
    "resource-discovery": "目录只能给出候选。历史报告先读 read_report，再按返回的本轮证据编号回读原文。",
    "video-metrics": "按已确认的日期逐日调用 query_video_metrics，可以并行。零条是有效结果。",
    "video-content": "转写只用 read_video_transcript。画面先分析再按需用证据生成报告。",
    "audience-report": "按指定来源准备材料，再用 materials_id 生成报告。也可先分别分析所选来源，再凭来源证据创建报告。",
    "comment-analysis": "只分析已选评论。需要报告先准备材料，否则调用 analyze_feedback 或 analyze_comments。",
    "danmaku-analysis": "汇总用 query_danmaku。分析用 analyze_feedback 或 analyze_danmaku。采集日期与播放位置分开。",
    "smart-comment": "先分析指定视频，按需分析反馈，再用本轮视频证据准备评论草稿。禁止发送。",
    "smart-danmaku": "先分析视频，按需分析反馈，再在已取证的时间范围内准备弹幕草稿。禁止发送。",
}
_DRAFT = "逐项引用本轮反馈中的 feedback_topic_id，同时提交反馈和视频证据编号。无可引用主题时请澄清。"
REFERENCES = {
    "smart-comment": {"feedback-driven": _DRAFT},
    "smart-danmaku": {"feedback-driven": _DRAFT},
    "resource-discovery": {
        "feedback-quotes": "只搜索用户明确给出的字面词。历史原文基于当次快照。按主题和原文编号回读，不能从片段推断整体分布。"
    },
    "video-metrics": {
        "metric-semantics": "bullet_count 统计上海时区指定自然日留存的弹幕条数。只查已结束日期。缺少回执不能当作零条。"
    },
}
DESCRIPTIONS = {
    "read_skill": "启用本轮技能，或分页读取该技能已声明的参考资料。",
    "ask_clarification": "向用户澄清条件。单独调用。",
    "read_history": "按游标读取本会话历史。",
    "read_report": "回看已指定的反馈报告。",
    "read_result": "分页读取本轮证据。复制当前工具返回的 evidence_id。",
    "search_feedback": "按用户字面词搜索已授权的快照原文。",
    "search_my_videos": "按标题或发布日期查询本人的视频候选。",
    "query_video_metrics": "查询指定日期的弹幕数。",
    "query_danmaku": "按冻结的上海时间范围查询弹幕总数。",
    "analyze_video_content": "按已确认的视频与区间采样画面。",
    "read_video_transcript": "检索指定播放区间的已发布音频转写。",
    "create_video_report": "为本轮视频证据创建报告。",
    "analyze_comments": "准备已指定的评论来源。",
    "analyze_danmaku": "准备已指定的弹幕来源。",
    "analyze_feedback": "分析已确认的反馈来源。",
    "prepare_feedback_materials": "准备报告所需的所有已确认反馈材料。",
    "generate_feedback_report": "用本轮材料生成反馈报告。",
    "create_feedback_report": "按本轮完成的分析或全部所选来源的证据创建报告。",
    "prepare_creator_interactions": "按指定类型准备草稿预览。",
    "prepare_comment_draft": "仅生成评论草稿供预览。",
    "prepare_danmaku_draft": "仅生成弹幕草稿供预览。",
}


def allowed(*skills):
    return (GENERAL.union(*(SKILLS[k] for k in skills))) & TOOLS


def granted(active, skills, permitted):
    """The same intersection controls both discovery and admission."""
    names = allowed(*set(active).intersection(skills))
    if permitted is not None:
        names &= permitted | GENERAL
    if not skills:
        names.discard("read_skill")
    return names


def video_arguments(scope):
    return {key: scope[key] for key in ("video_id", "start_ms", "end_ms") if key in scope}


def bind(schema, fixed, fields=()):
    """Narrow a fresh tool definition to host bindings and editable fields."""
    props = schema["properties"]
    available = fixed.keys() | set(fields)
    schema["properties"] = {k: v for k, v in props.items() if k in available}
    for key, value in fixed.items():
        props[key]["enum"] = [value]
        props[key].pop("description", None)
    schema["required"] = sorted(set(schema["required"]) | fixed.keys())
    schema["additionalProperties"] = False


def draft_items(tool, count, source, feedback):
    """The typed draft contract also applies to the generic creator tool."""
    items = deepcopy(BASELINE["tools"][tool]["inputSchema"]["properties"]["items"])
    if count:
        items.update(minItems=count, maxItems=count)
    entry = items["items"]
    fields = entry["properties"]
    if feedback:
        fields["feedback_topic_id"]["enum"] = [topic["id"] for topic in feedback["topics"]]
    else:
        del fields["feedback_topic_id"]
    if "playback_ms" in fields:
        fields["playback_ms"].update(minimum=source["startMs"], maximum=source["endMs"] - 1)
    entry["required"] = sorted(fields)
    return items


def definitions(names, skills, *, video_scope=None, items=None):
    result = []
    for name in sorted(names):
        params = deepcopy(BASELINE["tools"][name]["inputSchema"])
        if name == "read_skill":
            params["properties"]["name"]["enum"] = sorted(skills)
        if name == "analyze_video_content" and video_scope is not None:
            bind(params, video_arguments(video_scope))
        if items is not None and "items" in params["properties"]:
            params["properties"]["items"] = deepcopy(items)
        result.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": DESCRIPTIONS[name],
                    "parameters": params,
                },
            }
        )
    return result


def provider_definitions(names, skills, *, active=None, **options):
    """Narrow fresh provider schemas without changing host admission or the pinned inventory."""
    tools = []
    for entry in definitions(names, skills, **options):
        function = entry["function"]
        if function["name"] == "read_skill" and active is not None:
            # An ordinary plan grants one skill. Guided steps bind their own exact arguments.
            (skill,) = skills
            schema = function["parameters"]
            if skill not in active:
                function["description"] = "仅用名称启用本轮技能。"
                bind(schema, {"name": skill})
            elif resources := REFERENCES.get(skill):
                function["description"] = "分页读取已启用技能的参考资料。"
                bind(schema, {"name": skill}, ("resource", "offset", "limit"))
                schema["properties"]["resource"]["enum"] = sorted(resources)
                schema["required"].append("resource")
            else:
                continue  # A second activation without a reference cannot make progress.
        elif function["name"] == "ask_clarification":
            # Avoid llama.cpp grammar expansion. validate() still enforces 2,000 UTF-16 units.
            function["parameters"]["properties"]["question"].pop("maxLength", None)
        tools.append(entry)
    return tools


def check_skill(args, active, skills):
    name = args["name"]
    if name not in skills:
        raise AgentError("TOOL_NOT_AVAILABLE")
    if "resource" in args:
        if name not in active or args["resource"] not in REFERENCES.get(name, {}):
            raise AgentError("INVALID_TOOL_CALL")
    elif {"offset", "limit"} & args.keys():
        raise AgentError("INVALID_TOOL_CALL")


def _resource(text):
    return {"total_chars": len(text), "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def read_skill(args, active, grants, *, video_scope=None, adaptive=False):
    check_skill(args, active, SKILLS)
    name = args["name"]
    refs = REFERENCES.get(name, {})
    if "resource" in args:
        key = args["resource"]
        text = refs[key]
        start = args.get("offset", 0)
        limit = args.get("limit", 2048)
        if (
            type(start) is not int
            or not 0 <= start <= len(text)
            or type(limit) is not int
            or not 1 <= limit <= 4096
        ):
            raise AgentError("INVALID_ARGUMENTS")
        end = min(start + limit, len(text))
        page = text[start:end]
        details = {
            "content": page,
            "offset": start,
            "next_offset": end,
            "has_more": end < len(text),
            **_resource(text),
        }
        result = {"skill_name": name, "resource": key, "page": details}
        if not adaptive:
            # v9 clients consume the exact short page object.
            result["resource_page"] = details
            result["page"] = {"text": page, "next_offset": end, "complete": end == len(text)}
        return result
    names = sorted(SKILLS[name] & grants)
    schemas = []
    for entry in definitions(names, {name}, video_scope=video_scope):
        function = entry["function"]
        schemas.append(
            {
                "name": function["name"],
                "description": function["description"],
                "inputSchema": function["parameters"],
            }
        )
    return {
        "skill": {
            "name": name,
            "version": BASELINE["skills"][name]["version"],
            "instructions": GUIDES[name],
            "description": GUIDES[name],
            "tools": names,
        },
        "tools": names,
        "tool_schemas": schemas,
        "resources": [
            {"name": key, "length": len(value), **_resource(value)} for key, value in sorted(refs.items())
        ],
    }


class Rejected(AgentError):
    """Correctable before dispatch. Contains schema paths only, never rejected model data."""

    def __init__(self, calls, issues, *, duplicate=False):
        super().__init__("INVALID_TOOL_CALL")
        self.calls = [(cid, name, {}) for cid, name, _ in calls]
        self.issues = issues
        self.duplicate = duplicate


def argument_issue(rule, value, path="$"):
    """Return the first invalid declared path and reason without echoing any unknown key."""
    kind = rule["type"]
    if kind == "object":
        if not isinstance(value, dict):
            return path, "EXPECTED_OBJECT"
        props = rule["properties"]
        if value.keys() - props.keys():
            return path, "UNDECLARED_FIELD"
        for key in rule["required"]:
            if key not in value:
                return f"{path}.{key}", "REQUIRED"
        for key, item in value.items():
            if issue := argument_issue(props[key], item, f"{path}.{key}"):
                return issue
    elif kind == "array":
        if not isinstance(value, list) or not rule["minItems"] <= len(value) <= rule["maxItems"]:
            return path, "INVALID_ARRAY"
        for i, item in enumerate(value):
            if issue := argument_issue(rule["items"], item, f"{path}[{i}]"):
                return issue
    elif kind == "integer":
        if type(value) is not int or not rule["minimum"] <= value <= rule.get("maximum", MAX_LONG):
            return path, "INVALID_INTEGER"
    elif kind == "string":
        if (
            not isinstance(value, str)
            or re.search(r"[\x00\ud800-\udfff]", value)
            or len(value.strip()) < rule.get("minLength", 0)
            or java_length(value) > rule.get("maxLength", 4096)
        ):
            return path, "INVALID_STRING"
        if "enum" in rule and value not in rule["enum"]:
            return path, "INVALID_ENUM"
        if rule.get("format") == "date":
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except ValueError:
                return path, "INVALID_DATE"
    else:
        raise ValueError
    return None


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def validate(batch, active, *, skills=None, permitted=None):
    """Admit an entire batch against its initial grants. Never activate mid-batch."""
    if isinstance(active, bool):  # Initial Python API represented discovery by a boolean.
        active = {"resource-discovery"} if active else set()
    skills = SKILLS.keys() if skills is None else skills
    grants = granted(active, skills, permitted)
    prepared, ids, issues = [], set(), []
    if not isinstance(batch, list) or not 1 <= len(batch) <= 4:
        raise AgentError("INVALID_TOOL_CALL")
    try:
        for proposal in batch:
            cid, call = proposal["id"], proposal["function"]
            name, raw = call["name"], call["arguments"]
            if (
                proposal["type"] != "function"
                or not isinstance(cid, str)
                or not cid.strip()
                or len(cid) > 256
                or cid in ids
                or re.search(r"[\x00-\x1f\ud800-\udfff]", cid)
                or not isinstance(raw, str)
                or len(raw) > 65536
            ):
                raise ValueError
            ids.add(cid)
            if name not in grants:
                raise AgentError("TOOL_NOT_AVAILABLE")
            args = json.loads(raw, object_pairs_hook=_unique)
            prepared.append((cid, name, args))
            issue = argument_issue(BASELINE["tools"][name]["inputSchema"], args)
            if issue:
                issues.append({"call_index": len(prepared) - 1, "path": issue[0], "code": issue[1]})
                continue
            if name == "read_skill":
                check_skill(args, active, skills)
            if name == "search_my_videos" and (
                ("start_date" in args) != ("end_date" in args)
                or "start_date" in args
                and args["start_date"] >= args["end_date"]
            ):
                issues.append(
                    {"call_index": len(prepared) - 1, "path": "$.end_date", "code": "INVALID_DATE_PAIR"}
                )
        names = {item[1] for item in prepared}
        if len(batch) > 1 and not (
            names in ({"search_my_videos"}, {"query_video_metrics"}, {"read_result"})
            or names == {"analyze_comments", "analyze_danmaku"}
            and len(batch) == 2
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, RecursionError, OverflowError):
        raise AgentError("INVALID_TOOL_CALL") from None
    if issues:
        raise Rejected(prepared, issues)
    if any(
        (name, args) == (other, params)
        for i, (_, name, args) in enumerate(prepared)
        for _, other, params in prepared[:i]
    ):
        raise Rejected(prepared, [{"path": "$", "code": "DUPLICATE_CALL"}], duplicate=True)
    return prepared
