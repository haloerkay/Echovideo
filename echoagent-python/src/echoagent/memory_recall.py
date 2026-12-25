"""Select preferences for an ordinary chat from the owner's eligible snapshot."""

import re
import unicodedata

from .chat_window import size
from .feedback.scope import unquoted
from .memory_learning import style
from .native_dialog import sensitive

MAX_ITEMS = 4
MAX_BYTES = 4096
_TOPIC = re.compile(r"#([^#\n]{1,40})#")
_LITERAL = re.compile(r"\x60[^\x60]*\x60|'[^'\n]*'")
_REFUSAL = (
    r"(?:拒绝|禁止|请勿|切勿|无需|不要|别|不允许|不同意|不希望|不需要|不想|不许|不必|不再|"
    r"不(?:使用|采用|参考|引用|读取|提取|带入|依赖|根据|用)|忽略|跳过|关闭|暂停|忘记)"
)
_SKIP = re.compile(
    _REFUSAL + r".{0,24}(?:记忆|偏好|以前的|过去的|历史|#)" + r"|(?:记忆|偏好|历史).{0,12}" + _REFUSAL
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
    r"建议|适合|为我|不要|内容|方式|想要|我们|需要"
)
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
    return bool(_SKIP.search(compact))


def _terms(text):
    terms = set()
    for match in _TERMS.finditer(_FILLER.sub(" ", text)):
        word = match[1] or match[2]
        if word not in _STOP:
            terms.add(word)
            if len(terms) == 128:
                break
    return terms


_FACT_QUERY = re.compile(
    r"^(?:请问|请解释|请介绍|讲讲)?(?:什么是[^，。？！]{1,28}|[^，。？！]{1,32}?"
    r"(?:(?:是)?(?:谁|何时|哪年|如何|怎么|什么时候)(?:被)?(?:发明|发现|创立|提出)(?:的)?|"
    r"的(?:历史|起源|由来|定义|原理)(?:是什么)?|是什么意思))[？?。！! ]*$"
)


def select(message, page, topics, candidates):
    """Rank by scope, lexical relevance, recency and id. Never infer a topic or page."""
    query = _LITERAL.sub(" ", unquoted(message)).strip()
    if not query or sensitive(message) or declined(message) or _LIGHT.fullmatch(query):
        return []
    markers = {name.strip().casefold() for name in _TOPIC.findall(query)}
    exact = {topic["id"] for topic in topics if topic["name"].casefold() in markers}
    terms = _terms(_normalized(_TOPIC.sub(r" \1 ", query)))
    broad = not page and _OPEN.fullmatch(query)
    use_page = page and _CREATIVE.search(_TOPIC.sub(" ", query))
    factual = _FACT_QUERY.fullmatch(query)
    ranked = []
    for item in candidates:
        content = item["content"]
        if content["kind"] != "PREFERENCE" or sensitive(content["text"]):
            continue
        scope = content["scope"]
        text = _normalized(content["text"])
        overlap = len(terms & _terms(text))
        if scope["type"] == "TOPIC" and scope["key"] in exact:
            priority = 0
        elif use_page and scope == {"type": "VIDEO", "key": page}:
            priority = 1
        elif scope == {"type": "USER", "key": "self"} and (
            (overlap and not factual) or style(text) or _MANUAL_STYLE.fullmatch(text) or broad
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


def _embeddable(text):
    clean = re.sub(r"[\s\u200b-\u200f\ufeff]", "", _normalized(text))
    return 4 <= len(clean) and size(text) <= 512 and not (sensitive(text) or _PRIVATE.search(clean))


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
        or _FACT_QUERY.fullmatch(query)
        or dialogue.need(query)
        or not _terms(_normalized(query))
    ):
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
        if (
            key in seen
            or not _embeddable(value)
            or style(key)
            or _MANUAL_STYLE.fullmatch(key)
            or size([*texts, value]) > MAX_BYTES
        ):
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
        )
        if hit is not None:
            selected.append((2, eligible[hit]))
    return selected
