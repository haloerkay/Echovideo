"""Parse complete user declarations and identify a few unambiguous update keys."""

import re
import unicodedata

SAVE = re.compile(r"(?:请|帮我|麻烦)?(?:记住|记一下|记下来?|保存到记忆|存入记忆)[，,：: ]*(.*)", re.S)
SHORT = re.compile(r"(?:请|帮我)?(?:存|保存|存一下|存起来|记下|记住)(?:这一点|这条|刚才说的|刚才的偏好)?")
YES = re.compile(r"是的?|对的?|好[的啊]?|确认(?:保存)?|可以(?:保存)?")
NO = re.compile(r"(?:先)?(?:不|别|无需|不用|不要|不必|不想)(?:再)?(?:记|保存到记忆|保存|存一下|存起来)")
_CANCEL = re.compile(
    r"(?:拒绝|取消|撤回|不同意|不需要|不要|不必|不用|不再|别|禁止|请勿|不想|不允许|暂不|不)"
    r".{0,12}(?:记住|记下|记录|保存|存入|存储|记忆|写入|保留|存了)"
    r"|(?:取消|算了|不(?:打算|想|愿意|希望|要)?(?:存|记)|不要了|不用了|不需要了|不同意)"
    r"(?:了|吧|啊)?(?:谢谢|[，,。！!]|$)"
)
_SHORT_CANCEL = re.compile(
    r"(?:请|这次|本轮|暂时|先)*(?:否|不|不了|取消|算了|不用|不要|不需要|不必|不同意|拒绝|别记)"
    r"(?:了|吧|啊|啦)*(?:[，,。.!！].*)?"
)
_SEPARATOR = re.compile(
    r"[；;]|[，,。](?=\s*(?:我(?:叫|在|是|来自|就读|喜欢|偏好|更喜欢|希望你|的|计划)|偏好|个人事实|目标))"
)
LABELS = {"偏好": "PREFERENCE", "个人事实": "PROFILE", "目标": "GOAL"}
SELF = {"type": "USER", "key": "self"}
_STYLES = {
    "language": {"中文": "中文", "汉语": "中文", "英文": "英文", "英语": "英文"},
    "response_length": {"简短": "简短", "简洁": "简短", "短句": "简短", "详细": "详细", "详尽": "详细"},
    "response_format": {"分点": "分点", "表格": "表格"},
    "explanation_style": {
        "举例": "先举例",
        "先举例": "先举例",
        "先举例再解释": "先举例",
        "先讲原理": "先讲原理",
        "先给结论": "先给结论",
    },
}
_STYLE = re.compile(
    r"(?:(?:我|用户)(?:的回答偏好是|的偏好是|喜欢|更喜欢|偏好|希望)?|请)?"
    r"(?:你)?(?:以后|今后)?(?:请)?(?:(?:回答|回复|解释)(?:时)?(?:请|要|尽量|宜)?)?"
    r"(?:用|使用)?(中文|英文|汉语|英语|简短|短句|简洁|详细|详尽|分点|表格|举例|先举例再解释|先举例|先讲原理|先给结论)"
    r"(?:一点|一些|些|的方式)?(?:回答|回复|解释|说明)?"
)
_SCHOOL = re.compile(
    r"我(?:现在)?(?:来自|在|是|就读于|的学校是|转到|转学到)([\u4e00-\u9fff]{2,24}(?:大学|学院|中学|小学))(?:了|的|读书|上学|就读)?"
)
_NAME = re.compile(r"我(?:叫|的名字是)([\u4e00-\u9fffA-Za-z·]{1,20})")
_MIXED = re.compile(
    r"(.+?)[，,；;]\s*(?:顺便|同时|另外|然后|并且|再)(?:帮我)?"
    r"((?:查询|统计|查)视频[1-9]\d{0,18}(?:昨天|前天|在\d{4}-\d{2}-\d{2})的?弹幕(?:数|量)[。！!？?]?)"
)
_UNSAFE_CLAUSE = re.compile(
    r"顺便|同时|然后|另外|并且|再帮|也帮|改成.*(?:还是|或者)|[？?吗\r\n]|"
    r"[，,。；;]\s*(?:请|帮我|查询|分析|生成|发布|发送|记住|忘记|删除|不要|别)|"
    r"(?:不想|不希望|不许|不必|不要|不用|不准|禁止|切勿|请勿|别|无需|不能|拒绝).{0,10}(?:记|存|保留|收录|写入)"
    r"|不存了|忘记|忘掉"
)


def style(text: str) -> tuple[str, str] | None:
    normalized = unicodedata.normalize("NFKC", text).strip(" 。.!！")
    if re.fullmatch(r"(?:用户|我)(?:更)?喜欢(?:中文|汉语|英语|英文|表格)", normalized):
        return None
    match = _STYLE.fullmatch(normalized)
    if match:
        for field, values in _STYLES.items():
            if match[1] in values:
                return field, values[match[1]]


def identity(kind, text):
    """Never collapse arbitrary likes, goals, locations or unrelated facts."""
    if kind == "PREFERENCE":
        return style(text)
    if kind == "PROFILE":
        for key, pattern in (("school", _SCHOOL), ("name", _NAME)):
            if match := pattern.fullmatch(text.strip(" 。.!！")):
                return key, match[1]


def field(kind, text):
    """Only the affected self-scoped field gets a manual edit barrier."""
    key = identity(kind, text)
    return kind + "." + (key[0] if key else "other")


def split_metric(message):
    match = _MIXED.fullmatch(message.strip())
    if match and SAVE.fullmatch(match[1].strip()):
        return match[1].strip(), match[2]


def declined(text):
    text = re.sub(r"[\s\u200b-\u200f\ufeff]", "", unicodedata.normalize("NFKC", text))
    return bool(_CANCEL.search(text) or _SHORT_CANCEL.fullmatch(text))


def inline_batch(message):
    """None means a single declaration. An empty batch must not fall through to a single save."""
    match = SAVE.fullmatch(message)
    if not match or not _SEPARATOR.search(match[1]) or split_metric(message):
        return None
    parts = _SEPARATOR.split(match[1])
    if len(parts) > 8 or declined(message):
        return []
    facts, seen = [], {}
    for part in parts:
        fact = declaration(part)
        if not fact:
            return []
        key = identity(*fact)
        if key and seen.setdefault(key[0], key[1]) != key[1]:
            return []
        facts.append(fact)
    return facts


def declaration(fact, label=None):
    """Accept one user statement. Do not extract facts from quoted conversation."""
    fact = fact.strip()
    if (
        not fact
        or declined(fact)
        or _SEPARATOR.search(fact)
        or _UNSAFE_CLAUSE.search(fact)
        or re.search(r'[“”「」『』‘’"\x60]|\'[^\']+\'', fact)
    ):
        return None
    if label:
        return label, fact
    if labeled := re.fullmatch(r"(?:我的)?(偏好|个人事实|目标)[：: ]+(.+)", fact):
        return LABELS[labeled[1]], labeled[2]
    if re.fullmatch(r"我(?:喜欢|更喜欢|偏好|希望你|的回答偏好是|的偏好是).+", fact) or style(fact):
        return "PREFERENCE", fact
    if re.fullmatch(r"我(?:的(?:长期)?目标是|计划).+", fact):
        return "GOAL", fact
    if _SCHOOL.fullmatch(fact.strip(" 。.!！")) or re.fullmatch(
        r"我(?:叫|来自|在|就读于|是|住在|的名字是|的学校是).+", fact
    ):
        return "PROFILE", fact


def candidate(message, explicit):
    message = message.strip()
    if not explicit:
        if (
            style(message)
            and re.match(r"我(?:的回答偏好是|喜欢|更喜欢|偏好|希望你)", message)
            and re.search("回答|解释|回复|先举例|先讲原理|先给结论", message)
        ):
            return "PREFERENCE", message
        return None
    if match := SAVE.fullmatch(message):
        return declaration(match[1])


def standalone(message):
    """Permit short confirmation only for an actual first-person statement."""
    message = message.strip()
    if re.fullmatch(
        r"我(?:喜欢|更喜欢|偏好|希望你|的回答偏好是|的偏好是|的目标是|的长期目标是|就读于|的学校是|来自|的名字是|叫).+",
        message,
    ) or _SCHOOL.fullmatch(message.strip(" 。.!！")):
        return declaration(message)
