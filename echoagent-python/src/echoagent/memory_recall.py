"""Select preferences for an ordinary chat from the owner's eligible snapshot."""

import re
import unicodedata
from enum import Enum, auto

from .chat_window import size
from .feedback.scope import PROHIBIT, unquoted
from .memory_learning import style
from .native_dialog import sensitive

MAX_ITEMS = 4
MAX_BYTES = 4096
_TOPIC = re.compile(r"#([^#\n]{1,40})#")
_LITERAL = re.compile(r"\x60[^\x60]*\x60|'[^'\n]*'")
_REFUSAL = (
    rf"(?:拒绝|禁止|请勿|切勿|无需|不要|{PROHIBIT}|不允许|不同意|不希望|不需要|不想|不许|不必|不再|"
    r"不(?:使用|采用|参考|引用|读取|提取|带入|依赖|根据|结合|按|用)|忽略|跳过|关闭|暂停|忘记)"
)
_PERSONAL_DATA = (
    r"(?:记忆|偏好|喜好|习惯|口味|兴趣|爱好|记录|用户画像|个人资料|口吻|语气|风格|以前的|过去的|历史|个性化)"
)
_SKIP = re.compile(
    rf"{_REFUSAL}.{{0,24}}(?:{_PERSONAL_DATA}|#)|{_PERSONAL_DATA}.{{0,12}}{_REFUSAL}"
    r"|(?:按|用|给|提供|只谈|只讲|只说)(?:照|一个|一份)?(?:通用|一般|大众)(?:标准|情况|建议|方案|答案|回答|原则)"
)
# "Use only the supplied material" rules out the user's profile, even
# without naming it. Explicitly naming one's own preferences is different.
_EXCLUSIVE = re.compile(
    r"(?:只|仅|仅仅|完全)(?:能|可|要|需)?(?:按照|按(?!照)|基于|以|依据|根据|参照|参考|使用|采用|依照|考虑|看|用)"
    rf"(?!(?:(?:我(?:自己)?|本人|自己)(?:平时|平常|一贯|个人)?的?)?{_PERSONAL_DATA})"
)
_LIGHT = re.compile(
    r"(?:你好|您好|嗨|哈喽|在吗|早上好|早安|晚上好|晚安|谢谢|多谢|再见|拜拜|好的?|明白了|"
    r"hi|hello|thanks|ok|聊聊|随便聊聊|陪我聊聊天|讲个笑话|"
    r"(?:聊聊|说说|看看)?(?:今天|今日|明天)?的?天气(?:怎么样|如何)?)[呀啊哦嘛吧吗!！。？?，, ]*",
    re.I,
)
_CAPABILITY = re.compile(
    r"(?:请问|你好|您好)?[，,]?(?:你|您|助手|这个助手|系统|这里)?"
    r"(?:(?:到底|都|还|究竟|现在|具体)?(?:可以|会|能够?|支持)(?:为我|帮我)?"
    r"(?:提供|帮忙|干|做|帮|处理)?(?:点|些|一点|一些)?(?:什么|啥|哪些)(?:事|事情|功能|任务|服务|帮助)?"
    r"|(?:有|具备)(?:什么|哪些)(?:功能|技能|作用|能力)|是谁)[呢呀啊吗!！。？?]*"
)
# An open-ended request for inspiration has no specific subject. Retain
# compatibility with account-wide preferences for this request only.
_OPEN = re.compile(r"(?:请)?给我(?:些|点|一些|一点)?(?:灵感|创意)[吧呀。！？!?\s]*")
_CREATIVE = re.compile(r"视频|这个作品|当前作品|片子|镜头|拍摄|剪辑|脚本|文案|标题|字幕|封面|灵感|创意|选题")
# Legacy manually entered descriptions can be read without teaching the
# automatic learning path to treat them as new declarations.
_MANUAL_STYLE = re.compile(
    r"(?:普通短句|(?:回答|回复|回应)(?:宜|要|请)?(?:简洁|详细|简明|通俗易懂|直截了当))[。!]*"
)
# Split before extracting Han pairs. Removing stopwords afterwards would
# retain “欢草” from both “我喜欢草莓” and “我喜欢草原”.
_FILLER = re.compile(
    r"喜欢|我的|我想|帮我|给我|用户|偏好|习惯|希望|回答|回复|解释|介绍|一下|"
    r"请用|使用|一个|一些|一段|举例|讲讲|关于|这个|那个|什么|怎么|怎样|如何|总结|分析|时候|"
    r"建议|适合|为我|不要|内容|方式|想要|我们|需要|优先|推荐|倾向|偏爱|比较|通常|考虑|挑选|选择|"
    r"平时|平常|惯例|经常|本人|自己|常用|我爱|我会|口吻|语气|拍摄|视频|作品|片子|素材|"
    r"模板|设备|工具|方案|设计|效果|平台|计划|安排|帮忙|创意|灵感|一般"
)
# A generic medium alone ("video") cannot bind a topic. Posting verbs are
# useful even when the question and the preference use different forms.
_POSTING = re.compile(r"发布|上传|投稿|(?:发|传)(?:我|自己|的|这|个|新|一条){0,5}(?:视频|作品|片子|短片)")
# Use only specific local facets to bridge creator vocabulary. These labels
# are never sent to either model. "Audience" on its own is not a reply task.
_FRAME = re.compile(r"画幅|横竖屏|[横竖](?:屏|版|构图|向构图)|宽高比|画面比例")
_ORIGINAL = re.compile(r"原片|底片|原始(?:素材|文件|视频|照片)|素材原件|源(?:视频|文件)")
_PRAISE = re.compile(r"好评|赞扬|称赞|夸奖|表扬|好话|正面(?:评价|评论|反馈)")
_COMPLAINT = re.compile(r"投诉|差评|负评|质疑|批评|吐槽|抱怨|负面(?:评价|评论|反馈)")
_FEEDBACK = re.compile(r"观众|粉丝|网友|评论|留言|私信|反馈")
_REPLY = re.compile(r"回复|回应|答复|答疑|回帖|回评|回信|(?:怎么|怎样|如何|该|要)回(?!忆|顾|放)")
_HANDLE = re.compile(r"致谢|道谢|道歉|致歉|解释|表示理解|安抚|澄清|安慰|沟通|礼貌|感谢|倾听")
_STOP = {"with", "and", "for", "the", "please", "you", "your"}
_TERMS = re.compile(r"(?=([一-鿿]{2}))|([a-z][a-z0-9_+#-]+)")
_PRIVATE = re.compile(
    r"视频|作品|弹幕|评论|报告|用户编号|账号|帐号|身份|私密|住址|地址|电话|手机号码?|银行卡|邮箱|"
    r"授权|密文|凭证|私钥|https?://|/api/|@|#|\d{7,}|sk-[a-z0-9_-]{10,}",
    re.I,
)


def _normalized(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _compact(value):
    return re.sub(r"[\s\u200b-\u200f\ufeff]", "", _normalized(value))


def declined(message):
    # Check before stripping quoted strings: a user may quote the setting name.
    compact = _compact(message)
    return bool(_SKIP.search(compact) or _EXCLUSIVE.search(compact))


def _terms(text):
    terms = set()
    if _POSTING.search(text):
        terms.add("@posting")
    if _FRAME.search(text):
        terms.add("@frame")
    if _ORIGINAL.search(text):
        terms.add("@source")
    if _REPLY.search(text) or _HANDLE.search(text):
        praise, complaint = _PRAISE.search(text), _COMPLAINT.search(text)
        if praise or complaint or _FEEDBACK.search(text):
            terms.add("@response")
        if bool(praise) != bool(complaint):
            terms.add("@praise" if praise else "@complaint")
    for match in _TERMS.finditer(_FILLER.sub(" ", text)):
        word = match[1] or match[2]
        if word not in _STOP:
            terms.add(word)
            if len(terms) == 128:
                break
    return terms


# Keep response style, but avoid using the owner's interests when the
# task is an explanation, transformation, capability check or advice for others.
_FACT_QUERY = re.compile(
    r"什么是|什么叫|是什么意思|怎么回事|为什么|为何|是谁|谁(?:发明|提出|发现|创作)|"
    r"(?:原理|机制|作用|功能|用途|定义|目的|起源|概念|含义)(?:是?什么|如何|怎样)|"
    r"(?:有|起|是)?(?:什么|何)(?:作用|效果|用途|区别|不同|功能|含义|价值|影响|关系)|"
    r"是(?:如何|怎么|怎样).{1,15}的|含义|哪一?年|何年|最早|(?:的|发展|演变)历史|历史沿革|什么时候(?:被|发明|出现|诞生)|"
    r"(?:含|共有|中有|总共|一共)(?:有|了)?多少|多少(?:克|毫升|千米|公里|秒|分钟|年|个|本|种)|"
    r"(?:能否|能不能|可不可以|是否|可以|允许|支持).{0,18}(?:改|更换|查看|删除|添加|使用|设置)|"
    r"谁(?:想|说|写|提议)|(?:选|挑|推荐)的还是|(?:提到|说|讨论|介绍)了?(?:哪些|什么|谁)|"
    r"翻译|改写|润色|转述|读音|拼音|(?:英|日|德|法|中)(?:文|语)(?:怎么|如何|是)"
)
_THIRD_PARTY = re.compile(
    r"他人|别人|第三方|(?:另外|其他|别的|别家|另一)(?:一|个|名|位|家)*(?:人|用户|博主|主播|创作者|作者|账号|公司|团队)|"
    r"(?:给|帮|为|替|送|向|适合|关于|针对|供|让)(?:我|他|她)?的?(?:[他她]们?|"
    r"(?:堂|表)?[哥弟姐妹爸妈兄姊]{1,2}|长辈|家人|亲戚|父母|孩子|同学|同事|朋友|对象|伴侣|[男女]友|公司|单位|客户|读者|观众)|"
    r"(?:我(?:的)?)?(?:家人|孩子|朋友|同学|同事|客户|读者|观众)(?:想|要|该|如何|怎么|应该|适合|对)|"
    r"(?:按|照|参考|根据|基于|结合)(?:我|他|她)?的?(?:家人|同事|同学|朋友|客户|观众|粉丝|用户)的|"
    r"(?:分析|解释|讨论|介绍|评价).{0,10}(?:客户|同事|朋友|家人|观众|团队|公司)"
)
# Catalog actions and observations about an audience are not a request
# for a recommendation. Check these before keywords, topic or page scope.
_OPERATION = re.compile(
    r"筛选|过滤|挑出|选出|入选|选中|候选|精选|查找|查询|查查|检索|搜索|查一下|查一查|查看|"
    r"统计|汇总|导出|提取|列出|排序|倒序|正序|按时间|按日期|"
    r"播放量|点击率|点赞(?:量|数|最)|完播率|转化率|曝光量|浏览量|被.{0,4}推荐|"
    r"推荐(?:页|位|系统|量|排序|算法|机制|策略|次数|列表|榜|流量)|"
    r"(?:粉丝|网友|观众|用户|评论|留言|弹幕).{0,10}(?:怎么评价|给的建议|提的建议|建议|提到|提议|有几|有多少)|"
    r"(?:支持|是否|能否|可否|有没有).{0,12}(?:哪些|修改|更换|删除|编辑|添加|撤回|上传)"
)
# Distinguish asking for advice from looking up an existing habit. A lookup
# must have evidence in the local snapshot, never a nearest-neighbour guess.
_HABIT = re.compile(
    r"(?:我(?:自己)?|本人)(?:的)?(?:平时|平常|一般|通常|常常|经常|习惯|喜欢|偏爱|偏好|惯用)|"
    r"(?:我|本人)的.{0,16}(?:一般|通常|习惯|常用|偏好|喜好|平时|口吻|语气|风格)|"
    r"(?:按|照|符合|像|合|根据|基于|结合|参考)(?:我(?:自己)?的?|本人(?:的)?|自己的?)(?:口味|爱好|习惯|喜好)"
)
_APPLY = re.compile(
    r"(?:按|照|符合|像|合|根据|基于|结合|参考|沿用|依照)(?:我(?:自己)?的?|本人的?|自己的?|惯例)"
    r"|帮我|为我|替我|给我"
)
_REQUEST = re.compile(
    r"[?？]|哪|什么|啥|怎么|怎样|如何|还是|几点|几时|是否|吗|能否|记得|想买|想要|想入手|准备入手|"
    r"^(?:请|麻烦|求|想|需要|能不能)?(?:推荐|建议|挑|选|给|提|提供|搭配|写|帮|安排|规划|设计|定制|制作)"
)
_ADVICE = re.compile(
    r"推荐|建议|规划|安排|适合|合适|去哪|怎么买|想买|(?:想|准备|打算)入手|"
    r"(?:帮我|给我|替我|为我|该|想|要|怎么|如何|怎样|值得|应该)(?:选择|挑选|选|挑)|"
    r"(?:挑|选)(?:个|哪|一|几|什么|啥|些|点)|(?:买|选|挑|吃|喝|穿|用|读|听|看).{0,14}还是|"
    r"灵感|创意|搭配|搭一|设计|定制|制作|(?:帮我|为我|给我)(?:搭|做|定|拟|列)|写(?:个|一)|"
    r"(?:哪天|几点|什么时候).{0,12}(?:好|上传|发|投稿|拍|去)|"
    r"(?:做|买|用|吃|看|穿|读|听|喝|学|玩|养|种|送|带|找|去|放)(?:点儿?|些|个)?(?:什么|啥|哪种|哪款)|"
    r"(?:怎么|怎样|如何)(?:拍|写|做|剪|改|搭配|回复|回应)|"
    r"(?:什么|哪种)(?:颜色|风格|搭配|款式)|(?:怎样|怎么|如何).{0,12}(?:好|方便|适合|合适)"
)
_KEYWORD = re.compile(r"[a-z][a-z0-9_+#-]+(?: +[一-鿿]{1,6})?", re.I)
_SCAFFOLDING = re.compile(
    r"麻烦|请问|请|能否|可以|比较|想要|我想|帮我|为我|给我|替我|适合我的?|"
    r"推荐|建议|怎么|怎样|如何|哪个|哪些|哪儿|什么|去哪|还是|哪种|哪款|要不要|应该|挑选|选择|规划|安排|"
    r"一(?:个|部|份|些|张|款|对|副|双|条|本|下|种|台|点)|\s+|[，。？！,?!]+"
)


class _Intent(Enum):
    EXCLUDED = auto()
    OTHER = auto()
    LOOKUP = auto()
    PERSONAL = auto()
    ADVICE = auto()


def _intent(query):
    """Use the same intent gates for local matches and optional embedding."""
    direct = _compact(query)
    if _FACT_QUERY.search(direct) or _THIRD_PARTY.search(direct) or _OPERATION.search(direct):
        return _Intent.EXCLUDED
    apply = _APPLY.search(direct)
    if not apply and not _REQUEST.search(direct):
        return _Intent.OTHER
    if _HABIT.search(direct):
        return _Intent.PERSONAL if apply else _Intent.LOOKUP
    return _Intent.ADVICE if _ADVICE.search(direct) else _Intent.OTHER


def _style(text):
    return bool(style(text) or _MANUAL_STYLE.fullmatch(text))


def _topic(query):
    """A second view made only from the user's own unquoted words."""
    topic = " ".join(_SCAFFOLDING.sub(" ", query).split())
    if not _embeddable(topic, min_chars=2) or not _terms(_normalized(topic)):
        return None
    # Punctuation-only differences would count one decision twice.
    if re.sub(r"\W", "", topic) != re.sub(r"\W", "", query):
        return topic


def select(message, page, topics, candidates, *, contextual=False):
    """Rank by scope, lexical relevance, recency and id. Never infer a topic or page."""
    query = _LITERAL.sub(" ", unquoted(message)).strip()
    if not query or sensitive(message) or declined(message) or _LIGHT.fullmatch(query):
        return []
    markers = {name.strip().casefold() for name in _TOPIC.findall(query)}
    exact = {topic["id"] for topic in topics if topic["name"].casefold() in markers}
    terms = _terms(_normalized(_TOPIC.sub(r" \1 ", query)))
    broad = not page and not contextual and _OPEN.fullmatch(message.strip())
    direct = _TOPIC.sub(" ", query).strip()
    intent = _intent(direct)
    guidance = intent in {_Intent.PERSONAL, _Intent.ADVICE}
    use_page = page and guidance and _CREATIVE.search(direct)
    keyword = intent is _Intent.OTHER and not contextual and not page
    use_interests = guidance or intent is _Intent.LOOKUP or (keyword and _KEYWORD.fullmatch(direct))
    short_keyword = keyword and re.fullmatch(r"[一-鿿]{2,4}", direct)
    ranked = []
    for item in candidates:
        content = item["content"]
        if content["kind"] != "PREFERENCE" or sensitive(content["text"]):
            continue
        scope = content["scope"]
        text = _normalized(content["text"])
        related = _terms(text)
        if ("@praise" in terms and "@complaint" in related) or (
            "@complaint" in terms and "@praise" in related
        ):
            continue
        overlap = len(terms & related)
        if intent is not _Intent.EXCLUDED and scope["type"] == "TOPIC" and scope["key"] in exact:
            priority = 0
        elif use_page and scope == {"type": "VIDEO", "key": page}:
            priority = 1
        elif scope == {"type": "USER", "key": "self"} and (
            (overlap and (use_interests or (short_keyword and direct in text))) or _style(text) or broad
        ):
            priority = 2
        else:
            continue
        ranked.append((priority, -overlap, -item["sequence"], item["id"], text, item))
    selected, texts, seen = [], [], set()
    for priority, _, _, _, text, item in sorted(ranked):
        value = item["content"]["text"]
        if text in seen or size([*texts, value]) > MAX_BYTES:
            continue
        seen.add(text)
        texts.append(value)
        selected.append((priority, item))
        if len(selected) == MAX_ITEMS:
            break
    return selected


def _embeddable(text, *, min_chars=4):
    clean = _compact(text)
    if len(clean) < min_chars or size(text) > 512 or sensitive(text):
        return False
    # Audience material stays local even when no reply preference is found.
    # The semantic fallback must not revive an incompatible response style.
    return not any(rule.search(clean) for rule in (_PRIVATE, _FEEDBACK, _PRAISE, _COMPLAINT))


async def for_chat(message, page, topics, candidates, settings, *, contextual=False, index=None):
    """Preserve directly matched preferences. Add at most one unambiguous semantic hit."""
    if not settings.share_preferences or declined(message):
        return []
    selected = select(message, page, topics, candidates, contextual=contextual)
    if not settings.memory_embedding_port or page or contextual or len(selected) >= MAX_ITEMS:
        return selected
    if settings.memory_vectors and (index is None or _CAPABILITY.fullmatch(_compact(message))):
        return selected
    # Never ask for a second, potentially unrelated preference after a local
    # subject match. A style preference can still coexist with a semantic hit.
    if any(not _style(_normalized(item["content"]["text"])) for _, item in selected):
        return selected

    from . import dialogue, memory_semantic

    # Do not send a fragment left after stripping quoted or code material.
    query = message.strip()
    if (
        _LITERAL.sub(" ", unquoted(query)) != query
        or not _embeddable(message)
        or _LIGHT.fullmatch(query)
        or _OPEN.fullmatch(query)
        or _intent(query) is not _Intent.ADVICE
        or dialogue.need(query)
        or not _terms(_normalized(query))
    ):
        return selected

    topic = None
    if settings.memory_embedding_verify_topic:
        topic = _topic(query)
        if not topic:
            return selected

    # Scope, visibility, owner, expiration and admission are host decisions.
    # The endpoint receives only text and cannot propose a new reference.
    texts = [item["content"]["text"] for _, item in selected]
    seen = {_normalized(text) for text in texts}
    eligible = []
    for item in sorted(candidates, key=lambda row: (-row["sequence"], row["id"])):
        content = item["content"]
        if content["scope"] != {"type": "USER", "key": "self"} or content["kind"] != "PREFERENCE":
            continue
        value = content["text"]
        key = _normalized(value)
        if key in seen or not _embeddable(value) or _style(key) or size([*texts, value]) > MAX_BYTES:
            continue
        seen.add(key)
        eligible.append(item)
        if len(eligible) == memory_semantic.MAX_CANDIDATES:
            break
    if eligible and settings.memory_vectors:
        hit = await index.match(query, eligible, topic=topic)
    elif eligible:
        hit = await memory_semantic.match(
            settings.memory_embedding_port,
            settings.memory_embedding_model,
            query,
            [item["content"]["text"] for item in eligible],
            settings.memory_embedding_min_cosine,
            topic=topic,
        )
    else:
        return selected
    if hit is not None:
        selected.append((2, eligible[hit]))
    return selected
