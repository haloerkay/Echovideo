"""Select preferences for an ordinary chat from the owner's eligible snapshot."""

import re
import unicodedata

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
_PERSONAL_DATA = r"(?:记忆|偏好|喜好|习惯|口味|兴趣|爱好|记录|用户画像|个人资料|以前的|过去的|历史|个性化)"
_SKIP = re.compile(
    rf"{_REFUSAL}.{{0,24}}(?:{_PERSONAL_DATA}|#)|{_PERSONAL_DATA}.{{0,12}}{_REFUSAL}"
    r"|(?:按|用|给|提供|只谈|只讲|只说)(?:照|一个|一份)?(?:通用|一般|大众)(?:标准|情况|建议|方案|答案|回答|原则)"
)
# "Use only the supplied material" rules out the user's profile, even
# without naming it. Explicitly naming one's own preferences is different.
_EXCLUSIVE = re.compile(
    r"(?:只|仅|仅仅|完全)(?:能|可|要|需)?(?:按照|按(?!照)|基于|以|依据|根据|参照|参考|使用|采用|依照|考虑)"
    rf"(?!(?:我(?:自己)?的?|本人(?:的)?|自己的?)?{_PERSONAL_DATA})"
)
_LIGHT = re.compile(
    r"(?:你好|您好|嗨|哈喽|在吗|早上好|早安|晚上好|晚安|谢谢|多谢|再见|拜拜|好的?|明白了|"
    r"hi|hello|thanks|ok|聊聊|随便聊聊|陪我聊聊天|讲个笑话|"
    r"(?:聊聊|说说|看看)?(?:今天|今日|明天)?的?天气(?:怎么样|如何)?)[呀啊哦嘛吧吗!！。？?，, ]*",
    re.I,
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
    r"视频|作品|片子|素材|模板|设备|工具|方案|设计|效果|平台|计划|安排|帮忙|用户|创意|灵感|一般"
)
# A generic medium alone ("video") cannot bind a topic. Posting verbs are
# useful even when the question and the preference use different forms.
_POSTING = re.compile(r"发布|上传|投稿|(?:发|传)(?:我|自己|的|这|个|新|一条){0,5}(?:视频|作品|片子|短片)")
_STOP = {"with", "and", "for", "the", "please", "you", "your"}
_TERMS = re.compile(r"(?=([一-鿿]{2}))|([a-z][a-z0-9_+#-]+)")
_PRIVATE = re.compile(
    r"视频|作品|弹幕|评论|报告|用户编号|账号|帐号|身份|私密|住址|地址|电话|手机号码?|银行卡|邮箱|"
    r"授权|密文|凭证|私钥|https?://|/api/|@|#|\d{7,}|sk-[a-z0-9_-]{10,}",
    re.I,
)


def _normalized(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def declined(message):
    # Check before stripping quoted strings: a user may quote the setting name.
    compact = re.sub(r"[\s\u200b-\u200f\ufeff]", "", _normalized(message))
    return bool(_SKIP.search(compact) or _EXCLUSIVE.search(compact))


def _terms(text):
    terms = {"发布"} if _POSTING.search(text) else set()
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
    r"是(?:如何|怎么|怎样).{1,15}的|含义|哪一?年|何年|最早|历史|什么时候(?:被|发明|出现|诞生)|"
    r"(?:含|共有|中有|总共|一共)(?:有|了)?多少|多少(?:克|毫升|千米|公里|秒|分钟|年|个|本|种)|"
    r"(?:能否|能不能|可不可以|是否|可以|允许|支持).{0,18}(?:改|更换|查看|删除|添加|使用|设置)|"
    r"翻译|改写|润色|转述|读音|拼音|(?:英|日|德|法|中)(?:文|语)(?:怎么|如何|是)"
)
_THIRD_PARTY = re.compile(
    r"他人|别人|第三方|(?:另外|其他|别的|别家|另一)(?:一|个|名|位|家)*(?:人|用户|博主|作者|账号|公司|团队)|"
    r"(?:给|帮|为|替|送|向|适合|关于|针对|供|让)(?:我|他|她)?的?(?:[他她]们?|"
    r"(?:堂|表)?[哥弟姐妹爸妈兄姊]{1,2}|长辈|家人|亲戚|父母|孩子|同学|同事|朋友|对象|伴侣|[男女]友|公司|单位|客户|读者|观众)|"
    r"(?:我(?:的)?)?(?:家人|孩子|朋友|同学|同事|客户|读者|观众)(?:想|要|该|如何|怎么|应该|适合|对)|"
    r"(?:分析|解释|讨论|介绍|评价).{0,10}(?:客户|同事|朋友|家人|观众|团队|公司)"
)
# Overlap by itself does not imply permission to personalize incidental
# references. Admit first-person guidance and explicit creative requests.
_ADVICE = re.compile(
    r"推荐|建议|挑|选|规划|安排|还是|适合|合适|去哪|怎么买|想买|(?:想|准备|打算)入手|"
    r"灵感|创意|搭配|搭一|设计|定制|制作|(?:帮我|为我|给我)(?:搭|做|定|拟|列)|写(?:个|一)|"
    r"(?:哪天|几点|什么时候).{0,12}(?:好|上传|发|投稿|拍|去)|"
    r"(?:照|按|根据|基于|结合|参考)(?:我(?:自己)?的?|本人(?:的)?|自己的?)(?:习惯|偏好|口味|爱好|风格)|"
    r"(?:做|买|用|吃|看|穿|读|听|喝|学|玩|养|种|送|带|找|去|放)什么|"
    r"(?:什么|哪种)(?:颜色|风格|搭配|款式)|(?:怎样|怎么|如何).{0,12}(?:好|方便|适合|合适)"
)
_KEYWORD = re.compile(r"[a-z][a-z0-9_+#-]+(?: +[一-鿿]{1,6})?", re.I)
_SCAFFOLDING = re.compile(
    r"麻烦|请问|请|能否|可以|比较|想要|我想|帮我|为我|给我|替我|适合我的?|"
    r"推荐|建议|怎么|怎样|如何|哪个|哪些|哪儿|什么|去哪|还是|哪种|哪款|要不要|应该|挑选|选择|规划|安排|"
    r"一(?:个|部|份|些|张|款|对|副|双|条|本|下|种|台|点)|\s+|[，。？！,?!]+"
)


def _nonpersonal(query):
    return bool(_FACT_QUERY.search(query) or _THIRD_PARTY.search(query))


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


def select(message, page, topics, candidates):
    """Rank by scope, lexical relevance, recency and id. Never infer a topic or page."""
    query = _LITERAL.sub(" ", unquoted(message)).strip()
    if not query or sensitive(message) or declined(message) or _LIGHT.fullmatch(query):
        return []
    markers = {name.strip().casefold() for name in _TOPIC.findall(query)}
    exact = {topic["id"] for topic in topics if topic["name"].casefold() in markers}
    terms = _terms(_normalized(_TOPIC.sub(r" \1 ", query)))
    broad = not page and _OPEN.fullmatch(query)
    direct = _TOPIC.sub(" ", query).strip()
    personal = not _nonpersonal(direct)
    use_page = personal and page and _CREATIVE.search(direct)
    use_interests = personal and (_ADVICE.search(direct) or _KEYWORD.fullmatch(direct))
    short_keyword = personal and re.fullmatch(r"[一-鿿]{2,4}", direct)
    ranked = []
    for item in candidates:
        content = item["content"]
        if content["kind"] != "PREFERENCE" or sensitive(content["text"]):
            continue
        scope = content["scope"]
        text = _normalized(content["text"])
        overlap = len(terms & _terms(text))
        if personal and scope["type"] == "TOPIC" and scope["key"] in exact:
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
    clean = re.sub(r"[\s\u200b-\u200f\ufeff]", "", _normalized(text))
    return min_chars <= len(clean) and size(text) <= 512 and not (sensitive(text) or _PRIVATE.search(clean))


async def for_chat(message, page, topics, candidates, settings, *, contextual=False):
    """Preserve directly matched preferences. Add at most one unambiguous semantic hit."""
    if not settings.share_preferences or declined(message):
        return []
    selected = select(message, page, topics, candidates)
    if not settings.memory_embedding_port or page or contextual or len(selected) >= MAX_ITEMS:
        return selected

    from . import dialogue, memory_semantic

    query = _LITERAL.sub(" ", unquoted(message)).strip()
    if (
        not _embeddable(message)
        or not _embeddable(query)
        or _LIGHT.fullmatch(query)
        or _OPEN.fullmatch(query)
        or _nonpersonal(query)
        or not _ADVICE.search(query)
        or dialogue.need(query)
        or not _terms(_normalized(query))
    ):
        return selected

    topic = None
    if settings.memory_embedding_verify_topic:
        # A specific lexical hit already grounds this recommendation. Do not
        # re-rank only the remaining (unrelated) preferences in that case.
        topic = _topic(query)
        if not topic or any(not _style(_normalized(item["content"]["text"])) for _, item in selected):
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
    if eligible:
        hit = await memory_semantic.match(
            settings.memory_embedding_port,
            settings.memory_embedding_model,
            query,
            [item["content"]["text"] for item in eligible],
            settings.memory_embedding_min_cosine,
            topic=topic,
        )
        if hit is not None:
            selected.append((2, eligible[hit]))
    return selected
