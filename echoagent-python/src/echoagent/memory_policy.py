"""Shared account limits and exact search semantics from the Java personal memory store."""

import re
import unicodedata
from datetime import UTC, datetime

from .contracts import AgentError

PERSONAL_MAX_ITEMS = 1000
TOPIC_LIST_LIMIT = 100


def visible(item, now=None):
    expires = item["content"]["expiresAt"]
    return not expires or datetime.fromisoformat(expires) > (now or datetime.now(UTC))


class QuotaExceeded(AgentError):
    def __init__(self):
        super().__init__("MEMORY_QUOTA_EXCEEDED", 429)


def check_capacity(entries, additions):
    """The owner transaction holds the lock across counting and the entire write batch."""
    if additions:
        now = datetime.now(UTC)
        if sum(visible(item, now) for item in entries) + additions > PERSONAL_MAX_ITEMS:
            raise QuotaExceeded()


def topic_key(name):
    return unicodedata.normalize("NFKC", name.strip()).lower()


def listed_topics(entries):
    # agent_memory_topic uses utf8mb4_bin with ORDER BY name.
    return sorted(entries, key=lambda t: t["name"])[:TOPIC_LIST_LIMIT]


def _han(char):
    # Within a Unicode letter/number word this includes supplementary ideographs,
    # Han numerals and iteration marks. NFKC runs before tokenization.
    return unicodedata.name(char, "").startswith(
        ("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-")
    ) or (char in "々〇〻\U00016fe3" or "〡" <= char <= "〩")


def keywords(value, limit):
    """Match MemoryKeywords.terms in insertion order before intersecting sets."""
    terms = set()
    for match in re.finditer(r"[^\W_]+", unicodedata.normalize("NFKC", value).lower()):
        word = match[0]
        if len(word) <= 32:
            terms.add(word)
        for index, char in enumerate(word):
            if len(terms) >= limit:
                return terms
            if _han(char):
                terms.add(char)
                if len(terms) < limit and index + 1 < len(word) and _han(word[index + 1]):
                    terms.add(word[index : index + 2])
        if len(terms) >= limit:
            break
    return terms
