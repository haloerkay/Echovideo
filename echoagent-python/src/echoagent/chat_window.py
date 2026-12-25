"""Bounded, extractive projection of an already authorized chain, oldest text first."""

import json
import re
from dataclasses import dataclass

MAX_PAIRS = 4
MAX_BYTES = 6000
SCAN_PAIRS = 24
SOURCE_BYTES = 32768
SUMMARY_BYTES = 1800
TRIGGER_BYTES = 5632
TRIGGER_PAIRS = 8


def policy():
    return {
        "projectionVersion": "echovideo-v7",
        "recentMessages": MAX_PAIRS * 2,
        "chatBytes": MAX_BYTES,
        "scanPairs": SCAN_PAIRS,
        "sourceBytes": SOURCE_BYTES,
        "summaryBytes": SUMMARY_BYTES,
        "triggerBytes": TRIGGER_BYTES,
        "triggerPairs": TRIGGER_PAIRS,
    }


def size(data):
    return len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode())


@dataclass(frozen=True)
class Turn:
    sequence: int
    run_id: str
    user: str
    assistant: str
    clarification: bool = False
    digest_epochs: tuple[int, int] | None = None

    def pair(self):
        return {"user": self.user, "assistant": self.assistant}

    def dependency(self):
        # A derived answer outlives a rolling digest. Keep its permission
        # boundary without requiring the previous cache entry to still exist.
        return {"epochs": list(self.digest_epochs)} if self.digest_epochs else None


@dataclass(frozen=True)
class Projection:
    records: list[dict]
    mode: str
    summarized: int = 0
    digest: dict | None = None
    format_source: str | None = None

    def metadata(self):
        return {
            **({"chatDigest": self.digest} if self.digest else {}),
            "chatMode": self.mode,
            "chatPairs": len(self.records) - int(bool(self.summarized)),
            "chatSummaryPairs": self.summarized,
            "chatBytes": size(self.records),
        }


def _excerpt(text, length):
    text = " ".join(text.split())
    if len(text) <= length:
        return text
    return text[:length] + "…"


def _compact(older, available):
    # A row in summary is [question excerpt, answer excerpt]. Contiguous
    # indices map to the original session turn numbers. No generated claims.
    budget = min(SUMMARY_BYTES, available, size([t.pair() for t in older]) - 1)
    if budget < 1:
        return None
    for width in (128, 80, 48, 32, 20, 12, 8):
        record = {
            "abridged": True,
            "fromTurn": older[0].sequence,
            "throughTurn": older[-1].sequence,
            "summary": [[_excerpt(t.user, width), _excerpt(t.assistant, width)] for t in older],
        }
        if size([record]) <= budget:
            return record
    return None


def project(turns, recap=False):
    """Fit whole recent pairs first. Only trade older pairs for a shorter summary."""
    latest = turns[-1]
    recent = []
    for turn in reversed(turns[-MAX_PAIRS:]):
        candidate = [turn.pair(), *recent]
        if size(candidate) > MAX_BYTES:
            break
        recent = candidate
    if not recent:
        # Leave room for an older summary even with escaped control characters.
        recent = [{"user": latest.user[:300], "assistant": latest.assistant[:500], "abridged": True}]
    if len(turns) > len(recent) and (
        recap or len(turns) >= TRIGGER_PAIRS or size([t.pair() for t in turns]) >= TRIGGER_BYTES
    ):
        # Reserve at least two complete recent turns whenever they already fit.
        for count in range(len(recent), min(2, len(recent)) - 1, -1):
            tail = recent[-count:]
            older = turns[:-count]
            summary = _compact(older, MAX_BYTES - size(tail))
            if summary:
                return Projection([summary, *tail], "COMPACT", len(older))
    # A story's premise would otherwise disappear between the fourth pair
    # and the compaction threshold. Preserve the user's opening, not a guess.
    if len(turns) > len(recent) and re.search("故事|小说|童话|剧本|剧情", turns[0].user):
        opening = dict(abridged=True, fromTurn=turns[0].sequence, storyOpening=_excerpt(turns[0].user, 160))
        if size([opening, *recent]) <= MAX_BYTES and size([opening]) < size([turns[0].pair()]):
            return Projection([opening, *recent], "STORY", 1)
    return Projection(recent, "EXCERPT" if recent[-1].get("abridged") else "RECENT")
