"""Evidence gates for the optional two-stage feedback writer."""

import re

from ..contracts import AgentError

_QUOTES = re.compile(r'“([^”]*)”|「([^」]*)」|"([^"]*)"')
_REFERENCE = re.compile(
    r"(?<![a-zA-Z0-9_])(?:[DEGCKT]:?[1-9][0-9]*|[a-f0-9-]{36}:T[1-9][0-9]*)(?![a-zA-Z0-9_])"
)
_NUMBER = r"[0-9零〇一二两三四五六七八九十百千万]+"
_DATASET = re.compile(
    rf"(?:作者|观众|用户|反馈|弹幕|评论|消息|记录)(?:的)?(?:发言|评论|弹幕|消息|反馈|记录|人数|数量)?"
    rf"(?:一共|总共|共有|共计|合计|共|有|为|是|仅有|仅|约|至少|超过|不足|不到|近|达到?)?[\s:：]*{_NUMBER}(?:条|人|次)"
    rf"|(?:共计|合计|共有|共|总计|一共){_NUMBER}条(?:评论|弹幕|反馈|消息|记录|发言)"
    rf"|(?:本次|本批次?|这批|本报告|反馈样本)(?:共有|包含|包括|覆盖|涉及|处理|一共|合计|共|有|计)?{_NUMBER}条"
    rf"|(?:占比|好评率|负面率|正面率)(?:为|是|约|达到|达)?[\s:：]*{_NUMBER}(?:\.[0-9]+)?[%％]"
    rf"|(?:{_NUMBER}(?:\.[0-9]+)?[%％]|百分之{_NUMBER})的(?:观众|用户|评论|弹幕|反馈)"
)
_GENERALIZATION = re.compile(
    r"(?:大?多数|绝大部分|大部分|一半|半数|过半|所有|全体)\s*的?(?:观众|用户|评论|弹幕|反馈|人)"
    r"|全网\s*(?:都|一致)|普遍\s*(?:不满|认为|反映|吐槽|认可)|清一色|一边倒|一致认为"
)
_NEGATION = re.compile(r"(?:并非|并不是|倒不是|不是|算不上|谈不上|远非|并未|没有|并不|未必)\s*$")
_REPLY_INTENT = re.compile(
    r"请问|求问|求教|求解|求证|怎么|怎样|如何|为何|为什么|为啥|多少|多久|哪里|哪儿|哪个|什么|啥|谁|[？?]"
    r"|能否|是否|可否|能不能|可不可以|是不是|有没有|要不要|行不行|够用|有必要|纠结|犹豫|担心|可惜"
    r"|限制|兼容|区别|差异|推荐|值得|适合|建议|质疑|难用|缺失|不足|故障|缺陷|问题|吐槽|期待|希望|想看"
    r"|误解|搞错|不明白|(?:[吗么][呀啊呢]?|[呢吧])[？?。！!\s]*$"
)


def prose(text, sources):
    """The host owns counts. Only verbatim quotations may retain unsupported claims."""

    def verified(match):
        quote = next(q for q in match.groups() if q is not None)
        if not quote.strip() or not any(quote in value for value in sources):
            raise AgentError("INVALID_ANALYSIS")
        return " "

    generated = _QUOTES.sub(verified, text)
    if (
        _DATASET.search(generated)
        or any(not _NEGATION.search(generated[: m.start()]) for m in _GENERALIZATION.finditer(generated))
        or any(
            not any(token in source for source in sources)
            for token in (match.group() for match in _REFERENCE.finditer(generated))
        )
    ):
        raise AgentError("INVALID_ANALYSIS")


def source_texts(choice, evidence):
    return [
        text
        for i in choice.members
        for text in [evidence[i]["text"], *(row["text"] for row in evidence[i].get("replies", []))]
    ]


def grounded(draft, choice, evidence):
    """The legacy string format must resolve to exactly one expression in this topic."""
    ref = draft.replyDraftEvidence
    quote = ref if isinstance(ref, str) else ref.quote
    if len(quote) < 4 or not _REPLY_INTENT.search(quote):
        return False
    members = choice.members if isinstance(ref, str) else [ref.expressionId]
    return (
        sum(
            key in choice.members
            and not evidence[key].get("author")
            and (
                quote in evidence[key]["text"]
                or any(quote in r["text"] for r in evidence[key].get("replies", []))
            )
            for key in members
        )
        == 1
    )


def frames(video):
    """Only sample times with a single observed description can be cited by the writer."""
    selected, ambiguous = {}, set()
    for moment in video.get("moments", []):
        at = moment.get("atMs")
        text = moment.get("observation")
        if (
            type(at) is int
            and at in video.get("sampledAtMs", [])
            and video["startMs"] <= at < video["endMs"]
            and isinstance(text, str)
            and text.strip()
        ):
            if at in selected and selected[at] != text:
                ambiguous.add(at)
            selected[at] = text
    return {at: text for at, text in selected.items() if at not in ambiguous}


def comparison(claim, choice, observations):
    if not claim or choice.kind == "INTERACTION_NOISE" or not choice.frameMs:
        return ""
    at = choice.frameMs[0]
    if not (text := observations.get(at)):
        return ""
    timestamp = f"{at // 60000:02}:{at // 1000 % 60:02}"
    if claim not in (text, f"{timestamp} {text}"):
        raise AgentError("INVALID_ANALYSIS")
    return claim


def points(summary, topics, max_points):
    """A point selects a validated topic observation. Never reassign it to another title."""
    if not summary or len(summary) > max_points:
        return []
    permitted = {topic.title: topic.observation for topic in topics}
    result = []
    for line in summary:
        if not line or len(line) > 120 or "\n" in line or "\r" in line:
            return []
        if line in permitted.values():
            result.append(line)
            continue
        pair = re.fullmatch(r"([^：:\s][^：:\n]{0,13})[：:]\s*(.+)", line)
        if not pair or permitted.get(pair[1].strip()) != pair[2].strip():
            return []
        result.append(f"{pair[1].strip()}：{pair[2].strip()}")
    return result
